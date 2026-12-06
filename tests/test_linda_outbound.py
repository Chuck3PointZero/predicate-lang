# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Controlled paused writers exercise backpressure without network load."""
import asyncio
import json
import aiohttp
from aiohttp import web
import pytest
from linda.keys import KeyTable, digest
from linda.limits import Limits
from linda.outbound import Outbound
from linda.server import start
from test_linda import run


def test_writer_preserves_order_and_counts_inflight_bytes():
    async def body():
        entered, release = asyncio.Event(), asyncio.Event()
        sent, failures, missed = [], [], []
        class Socket:
            async def send_str(self, text):
                entered.set()
                await release.wait()
                sent.append(json.loads(text))
        output = Outbound(Socket(), Limits(), lambda: failures.append(True), missed.append)
        try:
            first, second = {"id": "1"}, {"id": "2"}
            await output.send(first)
            await entered.wait()
            await output.send(second)
            assert output.messages == 2 and output.bytes > 0
            release.set()
            for _ in range(20):
                if len(sent) == 2:
                    break
                await asyncio.sleep(0)
            assert sent == [first, second]
            assert output.messages == output.bytes == 0
            assert not failures and not missed
        finally:
            await output.aclose()
        assert output.task.done()
    run(body())


@pytest.mark.parametrize("limits", [Limits(outbound_messages=1), Limits(outbound_bytes=40)])
def test_overflow_closes_and_marks_lost_notifications_for_resync(limits):
    async def body():
        entered = asyncio.Event()
        failures, missed = [], []
        class Socket:
            async def send_str(self, text):
                entered.set()
                await asyncio.Event().wait()
        output = Outbound(Socket(), limits, lambda: failures.append(True), missed.append)
        await output.send({"event": "a"})
        await entered.wait()
        await output.send({"event": "second-notification"})
        assert output.closed and failures == [True] and sum(missed) == 2
        await output.aclose()
        assert output.task.done() and not output.items
    run(body())


def test_send_deadline_closes_writer_and_settles_task():
    async def body():
        failure = asyncio.Event()
        class Socket:
            async def send_str(self, text):
                await asyncio.Event().wait()
        output = Outbound(Socket(), Limits(send_timeout=.02), failure.set, lambda n: None)
        await output.send({"id": "reply"})
        await asyncio.wait_for(failure.wait(), 1)
        await output.aclose()
        assert output.task.done() and output.closed
    run(body())


@pytest.mark.parametrize("termination", ["revoke", "expiry"])
def test_paused_socket_does_not_block_producer_other_space_or_maintenance(monkeypatch, termination):
    async def body():
        blocked = asyncio.Event()
        original = web.WebSocketResponse.send_str
        async def paused(self, text, *args, **kwargs):
            if json.loads(text).get("id") == "reader":
                blocked.set()
                await asyncio.Event().wait()
            await original(self, text, *args, **kwargs)
        monkeypatch.setattr(web.WebSocketResponse, "send_str", paused)
        key = "outbound-test-credential"
        keys = KeyTable([{"name": "alice", "sha256": digest(key), "spaces": ["a", "b"]}])
        headers = {"Authorization": "Bearer " + key}
        runner, url, spaces = await start(keys=keys, tick_interval=.01,
            ws_session_ttl=.8 if termination == "expiry" else 30,
            limits=Limits(send_timeout=5, close_timeout=.2))
        try:
            async with aiohttp.ClientSession(headers=headers) as session:
                sock = await session.ws_connect(url + "/v1/s/a/ws?client=reader")
                await sock.send_json({"id": "reader", "op": "rd", "tuple": ["ready"]})
                for _ in range(300):
                    if spaces.get("a").waiting():
                        break
                    await asyncio.sleep(.01)
                assert spaces.get("a").waiting()
                async with session.post(url + "/v1/s/a/out", json={"tuple": ["ready"], "timeout": .2}) as response:
                    assert (await asyncio.wait_for(response.json(), 2))["status"] == "ok"
                await asyncio.wait_for(blocked.wait(), 1)
                async with session.post(url + "/v1/s/b/event", json={"client": "b", "rid": "lease", "tuple": ["later"], "lease": 50}) as response:
                    assert (await response.json())["status"] == "ok"
                for _ in range(100):
                    if not spaces.get("b").subscriptions():
                        break
                    await asyncio.sleep(.01)
                assert not spaces.get("b").subscriptions()
                if termination == "revoke":
                    keys.revoke("alice")
                message = await asyncio.wait_for(sock.receive(), 2)
                assert message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED)
        finally:
            await asyncio.wait_for(runner.cleanup(), 5)
        assert not [task for task in asyncio.all_tasks() if 'Outbound._write' in repr(task.get_coro())]
    run(body(), timeout=30)


@pytest.mark.parametrize("failure", ["overflow", "timeout", "close"])
def test_unsent_overflow_control_preserves_original_loss_count(failure):
    async def body():
        entered, failed = asyncio.Event(), asyncio.Event()
        missed = []
        class Socket:
            async def send_str(self, text):
                entered.set()
                await asyncio.Event().wait()
        output = Outbound(Socket(), Limits(outbound_messages=1, send_timeout=.02), failed.set, missed.append)
        control = lambda n: {"event": None, "kind": "overflow", "missed": n, "resync": True}
        try:
            await output.send(control(50))
            await entered.wait()
            if failure == "close":
                await output.aclose()
            elif failure == "timeout":
                await asyncio.wait_for(failed.wait(), 1)
            await output.send(control(30))  # overflow, or a delivery after closure
            assert sum(missed) == 80
            assert output.closed and not output.items
        finally:
            await output.aclose()
        assert output.task.done()
    run(body())


def test_disconnect_keeps_resync_mailbox_through_route_cleanup(monkeypatch):
    from linda.service import SpaceAdapter
    async def body():
        entered = asyncio.Event()
        observed = asyncio.get_running_loop().create_future()
        service_class = SpaceAdapter
        original_send, original_cancel = web.WebSocketResponse.send_str, service_class.cancel
        async def paused(sock, text, *args, **kwargs):
            if json.loads(text).get("event") == "expired-subscription":
                entered.set()
                await asyncio.Event().wait()
            return await original_send(sock, text, *args, **kwargs)
        async def cancel(service, client, target):
            if (client, target) == ("observer", "pending"):
                # The ordinary ticker may prune here. No subscription remains to
                # retain this mailbox.
                space.prune()
                observed.set_result((space.mailboxes.get("observer") is box, box.missed))
            return await original_cancel(service, client, target)
        monkeypatch.setattr(web.WebSocketResponse, "send_str", paused)
        monkeypatch.setattr(service_class, "cancel", cancel)
        runner, url, spaces = await start(tick_interval=30,
                                         limits=Limits(send_timeout=5))
        try:
            async with aiohttp.ClientSession() as session:
                sock = await session.ws_connect(url + "/v1/ws?client=observer")
                space = spaces.get("default")
                box = space.mailboxes["observer"]
                await sock.send_json({"id": "pending", "op": "rd", "tuple": ["later"]})
                for _ in range(300):
                    if space.waiting():
                        break
                    await asyncio.sleep(.01)
                assert space.waiting()
                await box.push({"event": "expired-subscription", "kind": "tuple", "tuple": ["earlier"], "seq": 1})
                await asyncio.wait_for(entered.wait(), 1)
                await sock.close()
                assert await asyncio.wait_for(observed, 2) == (True, 1)
                async with session.post(url + "/v1/events", json={"client": "observer", "timeout": 0}) as response:
                    assert (await response.json())["events"] == [
                        {"event": None, "kind": "overflow", "missed": 1, "resync": True}]
        finally:
            await asyncio.wait_for(runner.cleanup(), 5)
    run(body(), timeout=30)
