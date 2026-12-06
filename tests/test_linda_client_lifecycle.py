# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Small controlled transports exercise terminal cleanup without network load."""
import asyncio
import json
from types import SimpleNamespace

from aiohttp import WSMsgType, web
import pytest

from linda.client import RestConnector, WsConnector, run_program
from test_linda import linda_client, run


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = asyncio.Queue()
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        value = await self.incoming.get()
        if value is None:
            raise StopAsyncIteration
        return SimpleNamespace(type=WSMsgType.TEXT, data=value)

    async def send_json(self, payload):
        self.sent.put_nowait(payload)

    async def close(self):
        self.closed = True
        self.incoming.put_nowait(None)


@pytest.mark.parametrize("outcome", ["decode", "callback", "closed"])
def test_reader_failure_settles_every_request_and_keeps_first_error(outcome):
    async def body():
        sock = Socket()
        conn = WsConnector(sock, "client")
        def fail(_note):
            raise ValueError("event callback failed")
        conn.listen(fail if outcome == "callback" else lambda _: None)
        tasks = [asyncio.create_task(conn.request({"op": "rd"})) for _ in range(2)]
        for _ in tasks:
            await asyncio.wait_for(sock.sent.get(), 1)
        sock.incoming.put_nowait({"decode": "not JSON", "callback": '{"event":"sub"}',
                                  "closed": None}[outcome])
        results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 1)
        expected = {"decode": json.JSONDecodeError, "callback": ValueError,
                    "closed": ConnectionError}[outcome]
        assert all(isinstance(r, expected) for r in results)
        failure = await conn.wait_failure()
        assert results[0] is failure and results[1] is failure
        assert not conn.futures and not conn.early
        await conn.close()
        await conn.close()
        assert conn.reader.done() and conn.failure is failure
        with pytest.raises(expected):
            await conn.request({"op": "out"})
    run(body())


def test_send_failure_settles_existing_requests_without_unobserved_exceptions():
    async def body():
        unobserved = []
        asyncio.get_running_loop().set_exception_handler(lambda _loop, context: unobserved.append(context))
        sock = Socket()
        conn = WsConnector(sock, "client")
        waiting = asyncio.create_task(conn.request({"op": "rd"}))
        await sock.sent.get()
        async def fail(_payload):
            raise OSError("send failed")
        sock.send_json = fail
        with pytest.raises(OSError, match="send failed"):
            await conn.request({"op": "out"})
        with pytest.raises(OSError, match="send failed"):
            await asyncio.wait_for(waiting, 1)
        await conn.close()
        assert conn.futures == {} and conn.reader.done()
        assert not unobserved
    run(body())


def test_reader_failure_interrupts_a_blocked_send():
    async def body():
        sock = Socket()
        sending = asyncio.Event()
        async def blocked(_payload):
            sending.set()
            await asyncio.Future()
        sock.send_json = blocked
        conn = WsConnector(sock, "client")
        task = asyncio.create_task(conn.request({"op": "rd"}))
        await sending.wait()
        sock.incoming.put_nowait(None)
        with pytest.raises(ConnectionError):
            await asyncio.wait_for(task, 1)
        assert not conn.futures
        await conn.close()
    run(body())


def test_caller_cancellation_is_local_and_normal_reply_still_arrives():
    async def body():
        sock = Socket()
        conn = WsConnector(sock, "client")
        cancelled = asyncio.create_task(conn.request({"op": "rd"}))
        await sock.sent.get()
        other = asyncio.create_task(conn.request({"op": "rd"}))
        request = await sock.sent.get()
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert len(conn.futures) == 1 and conn.failure is None
        reply = {"id": request["id"], "status": "ok", "tuple": ["value"]}
        sock.incoming.put_nowait(json.dumps(reply))
        assert await asyncio.wait_for(other, 1) == reply
        assert not conn.futures
        await conn.close()
    run(body())


def test_early_notifications_and_early_callback_failure_cleanup():
    async def body():
        sock = Socket()
        conn = WsConnector(sock, "client")
        note = {"event": "sub", "kind": "match"}
        sock.incoming.put_nowait(json.dumps(note))
        async with asyncio.timeout(1):
            while not conn.early:
                await asyncio.sleep(0)
        received = []
        conn.listen(received.append)
        assert received == [note] and conn.early == []
        conn.early.append(note)
        def fail(_note):
            raise ValueError("early callback failed")
        with pytest.raises(ValueError, match="early callback failed"):
            conn.listen(fail)
        assert conn.early == []
        await conn.close()
        assert isinstance(conn.failure, ValueError)
    run(body())


def test_rest_poller_failure_reaches_runner_and_settles_pending_requests(monkeypatch):
    async def body():
        closed = []
        original = RestConnector.close
        async def close(conn):
            await original(conn)
            closed.append(conn)
        monkeypatch.setattr(RestConnector, "close", close)
        async def events(request):
            return web.json_response({"status": "unavailable"}, status=503)
        async def subscribe(request):
            return web.json_response({"status": "ok", "tuple": ["sub", 9999999999999]})
        app = web.Application()
        app.router.add_post("/v1/events", events)
        app.router.add_post("/v1/event", subscribe)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        try:
            with pytest.raises(ConnectionError, match="events: HTTP 503"):
                await asyncio.wait_for(run_program(url, "rest", linda_client.load_client_program(),
                    [("Role", {"name": "monitor"}),
                     ("Watch", {"pattern": [("str", "topic")], "expect": 1,
                                "lease": 60000, "renew": False})]), 2)
            assert len(closed) == 1
            assert closed[0].poller.done() and not closed[0].requests
            assert str(closed[0].failure) == "events: HTTP 503"
        finally:
            await runner.cleanup()
    run(body())


@pytest.mark.parametrize("failure", ["http", "decode", "callback"])
def test_rest_background_failure_cancels_pending_http_operation(failure):
    async def body():
        entered, cancelled = asyncio.Event(), asyncio.Event()
        class Response:
            def __init__(self, events):
                self.events = events
                self.status = 503 if events and failure == "http" else 200
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def json(self):
                if self.events:
                    if failure == "decode":
                        raise ValueError("decode failed")
                    return {"events": [{"event": "sub"}]}
                entered.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
        class Session:
            def post(self, url, **kwargs):
                return Response(url.endswith("/events"))
        conn = RestConnector("http://unused/v1", "client", Session())
        waiting = asyncio.create_task(conn.request({"op": "rd"}))
        await entered.wait()
        def callback(_note):
            raise ValueError("callback failed")
        conn.listen(callback)
        result = await asyncio.wait_for(asyncio.gather(waiting, return_exceptions=True), 1)
        assert result == [conn.failure]
        assert cancelled.is_set() and not conn.requests
        assert conn.poller.done()
        first = conn.failure
        await conn.close()
        assert conn.failure is first
    run(body())


def test_shutdown_failure_does_not_hide_original_reader_error():
    async def body():
        sock = Socket()
        conn = WsConnector(sock, "client")
        sock.incoming.put_nowait("not JSON")
        original = await conn.wait_failure()
        async def fail_close():
            raise OSError("close failed")
        sock.close = fail_close
        await conn.close()
        assert conn.failure is original
        assert isinstance(original, json.JSONDecodeError)
        assert conn.reader.done()
    run(body())
