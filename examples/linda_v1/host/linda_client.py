"""Linda client host: runs a client .pred program (../client) against a remote server.

The program's rules assert Op facts; this host sends each one over REST or WebSocket
and feeds the answer back as a Reply fact, until the program asserts Done.

Run:  python linda_client.py --server http://127.0.0.1:8765 --transport ws --role worker
      python linda_client.py --server ... --role master --tasks 20 --workers 3
      python linda_client.py --server ... --role evaluator --n 30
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

import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from linda_wire import from_fields, to_fields  # noqa: E402
from predicate.compiler import build, load_program  # noqa: E402
from predicate.runtime.engine import Engine  # noqa: E402

_PROGRAMS: dict[str, object] = {}


def load_client_program(project=None):
    project = os.path.abspath(project or os.path.join(HERE, "..", "client"))
    if project not in _PROGRAMS:
        path, _diags, proj = build(project)
        _PROGRAMS[project] = load_program(path, proj.root)
    return _PROGRAMS[project]


def ws_url(base):
    return base.replace("https://", "wss://").replace("http://", "ws://")


class RestConnector:
    """One HTTP request per operation; blocking ops long-poll and are re-issued after a
    server-side timeout (the server withdraws the timed-out request first)."""

    def __init__(self, base, client, session, poll=20.0):
        self.base, self.client, self.session, self.poll = base, client, session, poll

    async def request(self, msg):
        while True:
            body = dict(msg, client=self.client, rid=uuid.uuid4().hex, timeout=self.poll)
            async with self.session.post(f"{self.base}/v1/{msg['op']}", json=body) as r:
                payload = await r.json()
            if payload.get("status") != "timeout":
                return payload

    async def close(self):
        pass


class WsConnector:
    """One WebSocket per client; answers (even to blocked ops) are pushed by the server."""

    def __init__(self, sock, client):
        self.sock, self.client = sock, client
        self.futures: dict[str, asyncio.Future] = {}
        self.ids = itertools.count(1)
        self.reader = asyncio.create_task(self._read())

    @classmethod
    async def connect(cls, base, client, session):
        sock = await session.ws_connect(f"{ws_url(base)}/v1/ws?client={client}")
        return cls(sock, client)

    async def _read(self):
        async for msg in self.sock:
            if msg.type == aiohttp.WSMsgType.TEXT:
                payload = json.loads(msg.data)
                fut = self.futures.pop(str(payload.get("id")), None)
                if fut is not None and not fut.done():
                    fut.set_result(payload)
        for fut in self.futures.values():
            if not fut.done():
                fut.set_exception(ConnectionError("websocket closed"))

    async def request(self, msg):
        rid = str(next(self.ids))
        fut = asyncio.get_running_loop().create_future()
        self.futures[rid] = fut
        await self.sock.send_json(dict(msg, id=rid))
        return await fut

    async def close(self):
        await self.sock.close()
        self.reader.cancel()


def op_message(op):
    return {"op": op.op, "tuple": from_fields(op.fields, op.args)}


async def run_client(server, transport, role, facts=(), name=None, ssl_ctx=None, poll=20.0,
                     program=None):
    """Run one client program to completion; returns (summary, failures)."""
    program = program or load_client_program()
    name = name or f"{role}-{uuid.uuid4().hex[:6]}"
    engine = Engine(program)
    engine.assert_fact("Role", {"name": role})
    for template, slots in facts:
        engine.assert_fact(template, slots)
    connector_kw = {"ssl": ssl_ctx} if ssl_ctx is not None else {}
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(**connector_kw)) as session:
        conn = (await WsConnector.connect(server, name, session) if transport == "ws"
                else RestConnector(server, name, session, poll))
        pending: dict[asyncio.Task, str] = {}
        try:
            while True:
                engine.run()
                for op in [o for o in engine.step_outputs if o.template == "Op"]:
                    engine.retract(op)
                    pending[asyncio.create_task(conn.request(op_message(op)))] = op.tag
                done = engine.facts("Done")
                if done and not pending:              # finished, and every request answered
                    failures = [(f.tag, f.status) for f in engine.facts("Failed")]
                    return done[0].summary, failures
                if not pending:
                    raise RuntimeError(f"{name}: nothing to wait for and no Done")
                finished, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for t in finished:
                    tag = pending.pop(t)
                    payload = t.result()
                    fields, _args = to_fields(payload.get("tuple", []))
                    engine.assert_fact("Reply", {"tag": tag, "status": payload.get("status", "error"),
                                                 "fields": fields})
        finally:
            for t in pending:
                t.cancel()
            await conn.close()


def main():
    ap = argparse.ArgumentParser(description="Linda client running a .pred program")
    ap.add_argument("--server", required=True)
    ap.add_argument("--transport", choices=["ws", "rest"], default="ws")
    ap.add_argument("--role", choices=["master", "worker", "evaluator"], required=True)
    ap.add_argument("--name")
    ap.add_argument("--tasks", type=int, default=10)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--n", type=int, default=25)
    ap.add_argument("--cafile", help="trust this certificate (self-signed servers)")
    a = ap.parse_args()
    facts = {"master": [("Job", {"tasks": a.tasks, "workers": a.workers})],
             "evaluator": [("Compute", {"n": a.n})], "worker": []}[a.role]
    ctx = ssl.create_default_context(cafile=a.cafile) if a.cafile else None
    summary, failures = asyncio.run(run_client(a.server, a.transport, a.role, facts, a.name, ctx))
    print(f"{a.name or a.role}: {summary}")
    for tag, status in failures:
        print(f"  failed {tag}: {status}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
