# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Clients for the Linda server: REST and WebSocket connectors, and a runner that connects
a `.pred` client program to a space.

The runner speaks a small protocol with the program (see docs/linda.md, "Writing a client
in .pred"):

    the program asserts   Op(tag, op, fields, args, target, lease, existing)   output
    the runner asserts    Reply(tag, status, fields)                           input
                          Event(sub, kind, fields, seq)                        input, once the
                                                                               program subscribes
                          Tick(now)                                            std event, idem
    the program finishes  Done(summary); Failed(tag, status) records errors
"""
from __future__ import annotations

import asyncio
import itertools
import json
import time
import uuid

import aiohttp

from predicate.runtime.engine import Engine

from .wire import from_fields, to_fields


class NotificationOverflow(RuntimeError):
    """The notification stream lost data; restart only after explicit resynchronization."""

    def __init__(self, missed, resync=True):
        if type(missed) is not int or missed < 0 or type(resync) is not bool:
            raise ValueError("invalid notification overflow metadata")
        self.missed, self.resync = min(missed, (1 << 63) - 1), resync
        super().__init__("notification stream overflow")

    def include(self, notice):
        self.missed = min(self.missed + notice.missed, (1 << 63) - 1)
        self.resync = self.resync or notice.resync

    def __str__(self):
        return f"notification stream overflow: {self.missed} missed; resync={self.resync}"


def is_overflow(payload):
    return payload.get("event") is None and payload.get("kind") == "overflow"


def ws_url(base):
    return base.replace("https://", "wss://").replace("http://", "ws://")


def api_base(server, space=None):
    """Where a space's operations live: /v1/s/{space}, or /v1 for the default space."""
    return f"{server}/v1/s/{space}" if space else f"{server}/v1"


class _Connector:
    def __init__(self):
        self.failure = None
        self._stopped = asyncio.Event()

    def _fail(self, exc):
        if self.failure is None:
            self.failure = exc                    # keep the first failure through shutdown
            self._stopped.set()

    async def wait_failure(self):
        """Return the terminal failure, including failures before a listener starts."""
        await self._stopped.wait()
        return self.failure


class RestConnector(_Connector):
    """One HTTP request per operation; blocking ops long-poll and are re-issued after a
    server-side timeout (the server withdraws the timed-out request first)."""

    def __init__(self, base, client, session, poll=20.0):
        super().__init__()
        self.requests = set()
        self.base, self.client, self.session, self.poll = base, client, session, poll
        self.on_event = None
        self.poller = None

    async def request(self, msg):
        if self.failure is not None:
            raise self.failure
        sending = asyncio.create_task(self._request(msg))
        stopped = asyncio.create_task(self.wait_failure())
        self.requests.add(sending)
        try:
            await asyncio.wait((sending, stopped), return_when=asyncio.FIRST_COMPLETED)
            if self.failure is not None:
                raise self.failure
            return await sending
        except Exception as exc:
            self._fail(exc)
            raise
        finally:
            for task in (sending, stopped):
                if not task.done():
                    task.cancel()
            await asyncio.gather(sending, stopped, return_exceptions=True)
            self.requests.discard(sending)

    async def _request(self, msg):
        while True:
            body = dict(msg, client=self.client, rid=uuid.uuid4().hex, timeout=self.poll)
            async with self.session.post(f"{self.base}/{msg['op']}", json=body) as r:
                payload = await r.json()
            if payload.get("status") != "timeout":
                return payload

    def listen(self, on_event):
        """Start long-polling POST /v1/events (once); each notification goes to on_event."""
        if self.failure is not None:
            raise self.failure
        self.on_event = on_event
        if self.poller is None:
            self.poller = asyncio.create_task(self._poll())

    async def _poll(self):
        try:
            while True:
                body = {"client": self.client, "timeout": self.poll}
                async with self.session.post(f"{self.base}/events", json=body) as r:
                    if r.status >= 400:             # refused: polling won't help
                        raise ConnectionError(f"events: HTTP {r.status}")
                    payload = await r.json()
                for note in payload.get("events", []):
                    self.on_event(note)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail(exc)
        finally:
            self._fail(ConnectionError("REST notification poller stopped"))

    async def close(self):
        self._fail(ConnectionError("REST connector closed"))
        tasks = list(self.requests)
        if self.poller is not None:
            tasks.append(self.poller)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class WsConnector(_Connector):
    """One WebSocket per client; answers (even to blocked ops) are pushed by the server."""

    def __init__(self, sock, client):
        super().__init__()
        self.sock, self.client = sock, client
        self.futures: dict[str, asyncio.Future] = {}
        self.ids = itertools.count(1)
        self.session_id = uuid.uuid4().hex
        self.on_event = None
        self.early: list = []                       # notifications before listen()
        self.early_overflow = None                  # at most one retained control record
        self.reader = asyncio.create_task(self._read())

    @classmethod
    async def connect(cls, base, client, session):
        sock = await session.ws_connect(f"{ws_url(base)}/ws?client={client}")
        return cls(sock, client)

    def _fail(self, exc):
        super()._fail(exc)
        pending, self.futures = self.futures, {}
        for fut in pending.values():
            if not fut.done():
                fut.set_exception(self.failure)

    async def _read(self):
        try:
            async for msg in self.sock:
                if msg.type == aiohttp.WSMsgType.ERROR:
                    raise self.sock.exception() or ConnectionError("websocket error")
                if msg.type == aiohttp.WSMsgType.TEXT:
                    payload = json.loads(msg.data)
                    if "event" in payload:
                        if self.on_event is None:
                            if is_overflow(payload):
                                notice = NotificationOverflow(payload["missed"], payload["resync"])
                                if self.early_overflow is None:
                                    self.early_overflow = dict(payload)
                                    self.early.append(self.early_overflow)
                                else:
                                    notice.include(NotificationOverflow(self.early_overflow["missed"],
                                                                        self.early_overflow["resync"]))
                                    self.early_overflow.update(missed=notice.missed, resync=notice.resync)
                            else:
                                self.early.append(payload)
                        else:
                            self.on_event(payload)
                        continue
                    fut = self.futures.pop(str(payload.get("id")), None)
                    if fut is not None and not fut.done():
                        fut.set_result(payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail(exc)
        finally:
            self.early.clear()
            self.early_overflow = None
            self._fail(ConnectionError("websocket closed"))

    async def request(self, msg):
        if self.failure is not None:
            raise self.failure
        rid = f"{self.session_id}:{next(self.ids)}"
        fut = asyncio.get_running_loop().create_future()
        self.futures[rid] = fut
        sending = asyncio.create_task(self.sock.send_json(dict(msg, id=rid)))
        try:
            # Reader failure must settle a request even if its send is still blocked.
            done, _ = await asyncio.wait((sending, fut), return_when=asyncio.FIRST_COMPLETED)
            if sending in done:
                sending.result()
            return await fut
        except Exception as exc:
            self._fail(exc)
            self.reader.cancel()
            raise
        finally:
            self.futures.pop(rid, None)
            if not fut.done():
                fut.cancel()
            elif not fut.cancelled():
                fut.exception()                    # send failure may preempt awaiting the future
            if not sending.done():
                sending.cancel()
            await asyncio.gather(sending, return_exceptions=True)

    def listen(self, on_event):
        """Notifications are pushed on the same socket; hand them to on_event."""
        if self.failure is not None:
            raise self.failure
        self.on_event = on_event
        try:
            for note in self.early:
                on_event(note)
        except Exception as exc:
            self._fail(exc)
            self.reader.cancel()
            raise
        finally:
            self.early.clear()
            self.early_overflow = None

    async def close(self):
        previous = self.failure
        self._fail(ConnectionError("websocket closed"))
        try:
            await self.sock.close()
        except Exception as exc:
            if previous is None:
                self.failure = exc
                raise
        finally:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)


def op_message(op):
    """An Op fact of the client protocol -> the JSON request for the server."""
    msg = {"op": op.op, "tuple": from_fields(op.fields, op.args)}
    if op.op in ("event", "renew"):
        msg["lease"] = op.lease
    if op.op == "event":
        msg["existing"] = op.existing
    if op.op in ("renew", "unevent", "cancel"):
        msg["target"] = op.target
    return msg


def wall_ms():
    return int(time.time() * 1000)


async def run_program(server, transport, program, facts=(), name=None, ssl_ctx=None, poll=20.0,
                      tick_interval=0.1, space=None, key=None):
    """Run one client program to completion against a server; returns (summary, failures).

    `transport` is "ws" or "rest". Everything the program hears comes through one inbox:
    answers to its Ops, Event notifications, and Ticks. Between inbox items the engine runs
    to quiescence."""
    name = name or f"client-{uuid.uuid4().hex[:6]}"
    engine = Engine(program)
    for template, slots in facts:
        engine.assert_fact(template, slots)
    connector_kw = {"ssl": ssl_ctx} if ssl_ctx is not None else {}
    headers = {"Authorization": f"Bearer {key}"} if key else None
    base = api_base(server, space)
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(**connector_kw),
                                     headers=headers) as session:
        conn = (await WsConnector.connect(base, name, session) if transport == "ws"
                else RestConnector(base, name, session, poll))
        inbox: asyncio.Queue = asyncio.Queue()
        tasks: set[asyncio.Task] = set()
        outstanding = 0                             # Ops sent whose Reply has not been asserted
        ticker = tick_fact = None
        overflow = None

        def notification(note):
            nonlocal overflow
            if is_overflow(note):
                notice = NotificationOverflow(note["missed"], note["resync"])
                if overflow is None:
                    overflow = notice
                    inbox.put_nowait(("overflow", None, notice))
                else:
                    overflow.include(notice)
            elif overflow is None:
                inbox.put_nowait(("event", None, note))

        subscriptions = set()                      # event requests awaiting acceptance

        async def ask(op):
            try:
                payload = await conn.request(op_message(op))
            except Exception as e:                  # a dropped connection: report, don't hang
                payload = {"status": f"error: {e}"}
            inbox.put_nowait(("reply", op.tag, payload))

        async def tick():
            while True:
                await asyncio.sleep(tick_interval)
                inbox.put_nowait(("tick", None, wall_ms()))

        def spawn(coro):
            task = asyncio.create_task(coro)
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            return task

        async def watch_connection():
            inbox.put_nowait(("connection_error", None, await conn.wait_failure()))

        spawn(watch_connection())
        try:
            while True:
                if overflow is not None:
                    raise overflow
                if conn.failure is not None:
                    raise conn.failure
                engine.run()
                if tick_fact is not None:           # Tick is an event: it lasts one run
                    engine.retract(tick_fact)
                    tick_fact = None
                for op in [o for o in engine.step_outputs if o.template == "Op"]:
                    engine.retract(op)
                    if op.op == "event":
                        subscriptions.add(op.tag)
                    outstanding += 1
                    spawn(ask(op))
                done = engine.facts("Done")
                if done and not outstanding:        # finished, and every request answered
                    failures = [(f.tag, f.status) for f in engine.facts("Failed")]
                    return done[0].summary, failures
                if not outstanding and ticker is None:
                    raise RuntimeError(f"{name}: nothing to wait for and no Done")
                kind, tag, payload = await inbox.get()
                if kind in ("connection_error", "overflow"):
                    raise payload
                if kind == "reply":
                    outstanding -= 1
                    if tag in subscriptions:
                        subscriptions.discard(tag)
                        if payload.get("status") == "ok" and ticker is None:
                            conn.listen(notification)
                            ticker = spawn(tick())
                    fields, _args = to_fields(payload.get("tuple", []))
                    engine.assert_fact("Reply", {"tag": tag, "status": payload.get("status", "error"),
                                                 "fields": fields})
                elif kind == "event":
                    fields, _args = to_fields(payload.get("tuple", []))
                    engine.assert_fact("Event", {"sub": payload["event"], "kind": payload["kind"],
                                                 "fields": fields, "seq": payload.get("seq", 0)})
                else:
                    tick_fact = engine.assert_input("Tick", {"now": payload})
        finally:
            pending = list(tasks)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            await conn.close()
