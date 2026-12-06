"""Linda server host: the tuple space is the .pred program in ../server; this host only
moves messages between the network and that program's engine.

    REST       POST /v1/{out,in,rd,inp,rdp,eval,cancel}   JSON in, JSON out
               in/rd long-poll: the response waits for the tuple (or "timeout")
    WebSocket  GET  /v1/ws?client=NAME                     {"id", "op", ...} messages;
               answers are pushed as they happen, including answers to blocked ops
    Debug      GET  /v1/tuples, GET /v1/health

Run:  python linda_server.py --port 8765 [--cert cert.pem --key key.pem]
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import os
import ssl
import sys
import uuid

from aiohttp import WSMsgType, web

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from linda_wire import WireError, from_fields, to_fields  # noqa: E402
from predicate.compiler import build, load_program  # noqa: E402
from predicate.runtime.engine import Engine  # noqa: E402

SPACE_KEY = web.AppKey("space", object)
OPS = ("out", "in", "rd", "inp", "rdp", "eval", "cancel")


def load_space_program(project=None):
    project = project or os.path.join(HERE, "..", "server")
    path, _diags, proj = build(project)
    return load_program(path, proj.root)


class Space:
    """Owns the server engine. All calls happen on one event-loop thread, and each
    request runs to quiescence before the next (spec §12.1: one thread per engine)."""

    def __init__(self, program):
        self.engine = Engine(program)
        self.seq = itertools.count(1)
        self.routes: dict[tuple[str, str], callable] = {}   # (client, rid) -> async send(payload)

    def submit(self, client, rid, op, fields=(), args=(), target="", send=None):
        """Run one request. Returns [(send, payload)] for the caller to await."""
        if send is not None:
            self.routes[(client, rid)] = send
        slots = {"seq": next(self.seq), "client": client, "rid": rid, "op": op,
                 "fields": list(fields), "args": [list(a) for a in args], "target": target}
        res = self.engine.hook("request", [("Request", slots)])
        return self.deliveries(res.outputs)

    def deliveries(self, outputs):
        out = []
        for v in outputs:
            if v.template == "Reply":
                payload = {"id": v.rid, "status": v.status, "tuple": from_fields(v.fields)}
                send = self.routes.pop((v.client, v.rid), None)
                if send is not None:
                    out.append((send, payload))
            self.engine.retract(v)
        return out

    def tuples(self):
        return [from_fields(t.fields) for t in sorted(self.engine.facts("Tuple"), key=lambda t: t.seq)]

    def waiting(self):
        return [(w.client, w.rid, w.op) for w in self.engine.facts("Waiting")]


async def deliver(pairs):
    for send, payload in pairs:
        try:
            await send(payload)
        except (ConnectionError, RuntimeError):
            pass                                    # the receiver went away


def parse(body):
    op = body.get("op")
    values = body.get("tuple", body.get("pattern", []))
    fields, args = to_fields(values)
    return op, fields, args, str(body.get("target", ""))


def make_app(space: Space) -> web.Application:
    app = web.Application()

    async def rest(request: web.Request):
        op = request.match_info["op"]
        if op not in OPS:
            raise web.HTTPNotFound(text=f"unknown operation {op}")
        try:
            body = await request.json() if request.can_read_body else {}
            body["op"] = op
            _, fields, args, target = parse(body)
        except (WireError, json.JSONDecodeError) as e:
            return web.json_response({"status": f"error: {e}"}, status=400)
        client = str(body.get("client") or request.headers.get("X-Linda-Client") or f"rest-{uuid.uuid4().hex[:8]}")
        rid = str(body.get("rid") or uuid.uuid4().hex)
        timeout = float(body.get("timeout", 30))
        fut = asyncio.get_running_loop().create_future()

        async def send(payload):
            if not fut.done():
                fut.set_result(payload)

        await deliver(space.submit(client, rid, op, fields, args, target, send))
        try:
            return web.json_response(await asyncio.wait_for(asyncio.shield(fut), timeout))
        except (asyncio.TimeoutError, asyncio.CancelledError) as e:
            # withdraw the blocked request; if the answer won the race, return it
            space.routes.pop((client, rid), None)
            await deliver(space.submit(client, rid + ":cancel", "cancel", target=rid))
            if fut.done():
                return web.json_response(fut.result())
            if isinstance(e, asyncio.CancelledError):
                raise
            return web.json_response({"id": rid, "status": "timeout", "tuple": []})

    async def ws(request: web.Request):
        client = request.query.get("client") or f"ws-{uuid.uuid4().hex[:8]}"
        sock = web.WebSocketResponse(heartbeat=30)
        await sock.prepare(request)
        mine: set[str] = set()

        def sender(rid):
            async def send(payload):
                mine.discard(rid)
                if not sock.closed:
                    await sock.send_json(payload)
            return send

        try:
            async for msg in sock:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    body = json.loads(msg.data)
                    op, fields, args, target = parse(body)
                    rid = str(body["id"])
                except (WireError, json.JSONDecodeError, KeyError) as e:
                    await sock.send_json({"id": None, "status": f"error: {e}"})
                    continue
                if op not in OPS:
                    await sock.send_json({"id": rid, "status": f"error: unknown operation {op}"})
                    continue
                mine.add(rid)
                await deliver(space.submit(client, rid, op, fields, args, target, sender(rid)))
        finally:
            for rid in list(mine):                  # the connection is gone: withdraw its waits
                space.routes.pop((client, rid), None)
                await deliver(space.submit(client, rid + ":cancel", "cancel", target=rid))
        return sock

    async def tuples(_request):
        return web.json_response({"tuples": space.tuples(), "waiting": space.waiting()})

    async def health(_request):
        return web.json_response({"status": "ok"})

    app.router.add_post("/v1/{op}", rest)
    app.router.add_get("/v1/ws", ws)
    app.router.add_get("/v1/tuples", tuples)
    app.router.add_get("/v1/health", health)
    app[SPACE_KEY] = space
    return app


async def start(host="127.0.0.1", port=0, cert=None, key=None, program=None):
    """Start a server; returns (runner, base_url, space). Used by tests and demos."""
    space = Space(program or load_space_program())
    app = make_app(space)
    runner = web.AppRunner(app)
    await runner.setup()
    ctx = None
    if cert:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, key)
    site = web.TCPSite(runner, host, port, ssl_context=ctx)
    await site.start()
    actual = site._server.sockets[0].getsockname()[1]
    scheme = "https" if ctx else "http"
    return runner, f"{scheme}://{host}:{actual}", space


def main():
    ap = argparse.ArgumentParser(description="Linda tuple-space server (.pred)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--cert")
    ap.add_argument("--key")
    a = ap.parse_args()

    async def serve():
        runner, url, _ = await start(a.host, a.port, a.cert, a.key)
        print(f"linda server listening on {url}", flush=True)
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
