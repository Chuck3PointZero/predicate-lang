# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Control records traverse both real transports without becoming typed Events."""
import asyncio
import json
from types import SimpleNamespace

from aiohttp import WSMsgType, web
import pytest

from linda.client import NotificationOverflow, RestConnector, WsConnector, run_program
from predicate.runtime.engine import Engine
from test_linda import linda_client, run


@pytest.mark.parametrize("transport", ["rest", "ws"])
@pytest.mark.parametrize("overflow", [False, True])
def test_runner_notification_contract_and_cleanup(transport, overflow, monkeypatch):
    async def body():
        notices = ([{"event": None, "kind": "overflow", "missed": n, "resync": True}
                    for n in (2, 3, 4)] if overflow else
                   [{"event": "sub-1", "kind": "match", "tuple": ["topic", n], "seq": n}
                    for n in (1, 2, 3)])
        delivered = False
        closed, events = [], []
        original_assert = Engine.assert_fact
        def observe(engine, template, slots, *args, **kwargs):
            if template == "Event":
                events.append(slots)
            return original_assert(engine, template, slots, *args, **kwargs)
        monkeypatch.setattr(Engine, "assert_fact", observe)
        cls = WsConnector if transport == "ws" else RestConnector
        original_close = cls.close
        async def close(conn):
            await original_close(conn)
            closed.append(conn)
        monkeypatch.setattr(cls, "close", close)

        async def operation(request):
            return web.json_response({"status": "ok", "tuple": ["sub-1", 9999999999999]})
        async def poll(request):
            nonlocal delivered
            if delivered:
                await asyncio.sleep(0.01)
                return web.json_response({"events": []})
            delivered = True
            return web.json_response({"events": notices})
        async def websocket(request):
            sock = web.WebSocketResponse()
            await sock.prepare(request)
            async for message in sock:
                payload = json.loads(message.data)
                await sock.send_json({"id": payload["id"], "status": "ok",
                                      "tuple": ["sub-1", 9999999999999]})
                if payload["op"] == "event":
                    for notice in notices:
                        await sock.send_json(notice)
            return sock

        app = web.Application()
        app.router.add_post("/v1/events", poll)
        app.router.add_post("/v1/event", operation)
        app.router.add_post("/v1/unevent", operation)
        app.router.add_get("/v1/ws", websocket)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        try:
            task = run_program(url, transport, linda_client.load_client_program(),
                [("Role", {"name": "monitor"}),
                 ("Watch", {"pattern": [("str", "topic"), ("?int", "")],
                            "expect": 3, "lease": 60000, "renew": False})])
            if overflow:
                with pytest.raises(NotificationOverflow) as caught:
                    await asyncio.wait_for(task, 3)
                assert caught.value.resync is True
                assert caught.value.missed == 9
                assert events == []
            else:
                assert await asyncio.wait_for(task, 3) == ("saw 3 match(es), total 6", [])
                assert [e["sub"] for e in events] == ["sub-1"] * 3
                assert [e["seq"] for e in events] == [1, 2, 3]
                assert [e["fields"][-1] for e in events] == [("int", str(n)) for n in (1, 2, 3)]
            assert len(closed) == 1
            background = closed[0].reader if transport == "ws" else closed[0].poller
            assert background.done()
        finally:
            await runner.cleanup()
    run(body())


def test_early_overflow_notices_are_coalesced_and_count_saturates():
    async def body():
        messages = asyncio.Queue()
        class Socket:
            def __aiter__(self):
                return self
            async def __anext__(self):
                return await messages.get()
            async def close(self):
                pass
        conn = WsConnector(Socket(), "client")
        try:
            for n in ((1 << 63) - 1, 1, 2):
                messages.put_nowait(SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(
                    {"event": None, "kind": "overflow", "missed": n, "resync": True})))
            async with asyncio.timeout(1):
                while not messages.empty():
                    await asyncio.sleep(0)
            assert len(conn.early) == 1
            notes = []
            conn.listen(notes.append)
            assert notes == [{"event": None, "kind": "overflow", "missed": (1 << 63) - 1,
                              "resync": True}]
            assert conn.early == [] and conn.early_overflow is None
        finally:
            await conn.close()
    run(body())
