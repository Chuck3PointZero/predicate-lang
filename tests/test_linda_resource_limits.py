# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import asyncio
import os

import aiohttp
import pytest
from urllib.parse import urlsplit

from linda.limits import Limits, Quotas, actor, measure
from linda.server import Space, Spaces, load_space_program
from linda.wire import to_fields
from test_failure_containment import call
from test_linda import run, with_server


def make_space(**options):
    return Space(load_space_program(), quotas=Quotas(Limits(**options)))


@pytest.mark.parametrize("options", [
    {"send_timeout": float("inf")}, {"send_timeout": float("nan")},
    {"send_timeout": 0}, {"close_timeout": 31}, {"spaces": True}, {"space": {"tuples": -1}},
    {"space": {"tuple_bytes": 1.5}},
])
def test_unbounded_or_invalid_budget_configuration_is_rejected(options):
    with pytest.raises(ValueError):
        Limits(**options)


def test_tuple_admission_and_take_release_capacity_without_fault():
    space = make_space(space={"tuples": 1})
    assert call(space, "a", "one", "out", ["one"])["status"] == "ok"
    assert "quota" in call(space, "a", "two", "out", ["two"])["status"]
    assert not space.engine.failure
    assert not space.routes
    assert call(space, "a", "take", "in", ["one"])["tuple"] == ["one"]
    assert call(space, "a", "after", "out", ["after"])["status"] == "ok"


@pytest.mark.parametrize("options,values", [
    ({"request_bytes": 20}, ["x" * 30]),
    ({"fields": 2}, [1, 2, 3]),
    ({"space": {"tuple_bytes": 100}}, ["x" * 100]),
])
def test_byte_and_field_limits_reject_before_native_allocation(options, values):
    space = make_space(**options)
    response = call(space, "a", "large", "out", values)
    assert response["status"].startswith("error:")
    assert not space.engine.facts("Tuple")
    assert not space.engine.facts("Request")
    assert not space.routes
    assert not space.quotas.pending
    assert not space.engine.failure


def test_aggregate_eval_budget_cannot_be_bypassed_by_valid_individual_fields():
    space = make_space(eval_fields=1)
    field = {"eval": "square", "args": [2]}
    assert "aggregate eval" in call(space, "a", "many", "eval", [field, field])["status"]
    assert call(space, "a", "one", "eval", [field])["tuple"] == [4]
    space = make_space(eval_work=1_000_000)
    expensive = {"eval": "count_primes", "args": [1000]}
    assert "aggregate eval" in call(space, "a", "cost", "eval", [expensive, expensive])["status"]
    assert not space.engine.facts("Tuple")


def test_global_and_principal_storage_reservations_cover_concurrent_spaces():
    spaces = Spaces(load_space_program(), limits=Limits(
        global_limits={"tuples": 2}, principal={"tuples": 1}))
    a, b = spaces.get("a"), spaces.get("b")
    assert call(a, "alice:c", "one", "out", ["a"])["status"] == "ok"
    assert "principal tuples" in call(b, "alice:c", "two", "out", ["b"])["status"]
    assert call(b, "bob:c", "three", "out", ["b"])["status"] == "ok"
    assert "global tuples" in call(b, "carol:c", "four", "out", ["c"])["status"]
    assert call(a, "alice:c", "take", "in", ["a"])["status"] == "ok"
    assert call(b, "carol:c", "after", "out", ["c"])["status"] == "ok"


def test_pending_reservations_precede_async_mutation():
    spaces = Spaces(load_space_program(), limits=Limits(global_limits={"tuples": 1}))
    a, b = spaces.get("a"), spaces.get("b")
    fields, args = to_fields(["future"])
    token = spaces.quotas.reserve(a, "alice:c", "pending", "out", fields, args)
    assert "global tuples" in call(b, "bob:c", "blocked", "out", ["next"])["status"]
    spaces.quotas.release(token)
    assert call(b, "bob:c", "released", "out", ["next"])["status"] == "ok"


def test_mailbox_counts_bytes_and_visible_overflow_release_on_drain():
    space = make_space(mailbox_items=1, mailbox_bytes=100, space={"mailboxes": 1})
    box = space.mailbox("a")
    box.append({"event": "s", "tuple": ["one"]})
    box.append({"event": "s", "tuple": ["two"]})
    assert len(box.items) == 1 and box.missed == 1
    drained = box.take()
    assert drained[0]["kind"] == "overflow" and drained[0]["resync"]
    assert box.bytes == box.missed == 0
    box.append({"event": "s", "tuple": ["x" * 200]})
    assert not box.items and box.missed == 1
    box.take()
    space.prune()
    assert not space.mailboxes
    space.mailbox("b")


def test_subscription_reserves_future_mailbox_slot_even_without_initial_notifications():
    space = make_space(space={"mailboxes": 1})
    fields, args = to_fields(["topic"])
    def subscribe(client, rid):
        replies = []
        for send, payload in space.submit(client, rid, "event", fields=fields, args=args,
                lease=1000, existing=False, send=replies.append):
            send(payload)
        return replies[0]
    assert subscribe("a", "one")["status"] == "ok"
    assert "mailboxes" in subscribe("b", "two")["status"]
    assert len(space.subscriptions()) == 1
    assert not space.engine.failure


def test_rates_expire_and_internal_cleanup_can_release_at_the_limit():
    now = [0]
    quotas = Quotas(Limits(rate_principal=1), clock=lambda: now[0])
    space = Space(load_space_program(), quotas=quotas)
    fields, args = to_fields(["later"])
    assert space.submit("a", "pending", "in", fields=fields, args=args, send=lambda x: None) == []
    assert "rate" in call(space, "a", "blocked", "out", ["no"])["status"]
    space.cancel("a", "pending")
    assert not space.waiting()
    now[0] = 1
    assert call(space, "a", "after", "out", ["yes"])["status"] == "ok"


def test_connection_slots_are_released_and_other_principal_can_progress():
    space = make_space(principal={"connections": 1})
    quotas = space.quotas
    quotas.connect(space, "alice:one")
    from linda.limits import Limited
    with pytest.raises(Limited, match="connections"):
        quotas.connect(space, "alice:two")
    quotas.connect(space, "bob:one")
    quotas.disconnect(space, "alice:one")
    quotas.connect(space, "alice:two")
    quotas.disconnect(space, "alice:two")
    quotas.disconnect(space, "bob:one")
    assert space.connections == 0


def test_wait_capacity_released_by_cancellation_and_subscription_capacity_by_expiry():
    now = [0]
    space = Space(load_space_program(), clock=lambda: now[0], quotas=Quotas(
        Limits(space={"waits": 1, "subscriptions": 1})))
    fields, args = to_fields(["topic"])
    assert not space.submit("a", "wait", "in", fields=fields, args=args, send=lambda p: None)
    assert "waits" in call(space, "b", "too-many", "in", ["absent"])["status"]
    space.cancel("a", "wait")
    assert not space.waiting()
    assert not space.submit("b", "next", "in", fields=fields, args=args, send=lambda p: None)
    space.cancel("b", "next")
    replies = []
    for send, payload in space.submit("a", "sub", "event", fields=fields, args=args,
                                      lease=10, send=replies.append):
        send(payload)
    assert replies[0]["status"] == "ok"
    now[0] = 20
    space.tick()
    assert not space.subscriptions()
    assert not space.usage["totals"]["subscriptions"]
    assert not space.quotas.pending


def test_notification_fanout_rejected_before_tuple_mutation():
    space = make_space(delivery_messages=1)
    fields, args = to_fields(["topic"])
    for client in ("a", "b"):
        replies = []
        for send, payload in space.submit(client, "sub", "event", fields=fields, args=args,
                                          lease=1000, existing=False, send=replies.append):
            send(payload)
        assert replies[0]["status"] == "ok"
    assert "fanout" in call(space, "a", "write", "out", ["topic"])["status"]
    assert not space.tuples()
    assert not space.engine.failure


def test_http_body_and_websocket_frame_bounds_leave_followups_usable():
    async def body(url, space):
        async with aiohttp.ClientSession() as session:
            async with session.post(url + "/v1/out", json={"tuple": ["ok"], "unused": "x" * 2000}) as response:
                assert response.status == 413
            ws = await session.ws_connect(url + "/v1/ws?client=a")
            await ws.send_json({"id": "large", "op": "out", "tuple": ["x" * 2000]})
            message = await ws.receive()
            assert message.type == aiohttp.WSMsgType.CLOSE and message.data == 1009
            await ws.close()
            async with session.post(url + "/v1/out", json={"tuple": ["ok"]}) as response:
                assert (await response.json())["status"] == "ok"
            assert not space.engine.failure
    run(with_server(body, limits=Limits(request_bytes=256)))


def test_unauthenticated_ingress_rate_window_releases_capacity():
    async def body(url, space):
        now = [0]
        space.quotas.clock = lambda: now[0]
        async with aiohttp.ClientSession() as session:
            async with session.get(url + "/v1/health") as response:
                assert response.status == 200
            async with session.get(url + "/v1/health") as response:
                assert response.status == 429
            now[0] = 1
            async with session.get(url + "/v1/health") as response:
                assert response.status == 200
    run(with_server(body, limits=Limits(rate_global=1)))


def test_raw_idle_connections_are_bounded_and_release_on_close():
    async def body():
        from linda.server import start
        runner, url, _ = await start(limits=Limits(global_limits={"connections": 1}))
        peer = urlsplit(url)
        first = second = None
        try:
            reader, first = await asyncio.open_connection(peer.hostname, peer.port)
            extra, second = await asyncio.open_connection(peer.hostname, peer.port)
            assert await asyncio.wait_for(extra.read(1), 1) == b""
            first.close()
            await first.wait_closed()
            async with asyncio.timeout(2):
                while runner.server.connections:
                    await asyncio.sleep(0)
            async with aiohttp.ClientSession() as session:
                async with session.get(url + "/v1/health") as response:
                    assert response.status == 200
        finally:
            if first: first.close()
            if second: second.close()
            await runner.cleanup()
    run(body())
