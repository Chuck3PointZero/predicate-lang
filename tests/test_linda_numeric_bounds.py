# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import aiohttp
import pytest

from linda.server import (Space, MAX_INTEGER, MAX_LEASE, MAX_TIMEOUT,
                          checked_timeout, load_space_program, parse)
from linda.wire import WireError, to_fields
from test_linda import run, with_server


INVALID_LEASES = [-1, 2**63, -(2**63)-1, 1.5, True, False, None,
                  "1000", "bad", float("inf"), float("-inf"), float("nan")]
INVALID_TIMEOUTS = [-1, 301, 10**1000, True, None, "1", "bad",
                    float("inf"), float("-inf"), float("nan")]


@pytest.mark.parametrize("value", INVALID_LEASES + [0])
def test_invalid_subscription_lease_is_a_wire_error(value):
    with pytest.raises(WireError):
        parse({"op": "event", "lease": value, "tuple": ["topic"]})


@pytest.mark.parametrize("value", INVALID_TIMEOUTS)
def test_invalid_timeout_is_a_wire_error(value):
    with pytest.raises(WireError):
        checked_timeout(value)


def submit(space, rid, op, values, **kwargs):
    fields, args = to_fields(values)
    replies = []
    for send, payload in space.submit("alice", rid, op, fields=fields, args=args,
                                      send=replies.append, **kwargs):
        send(payload)
    return replies


def test_direct_submission_validation_preserves_live_state_and_followups():
    space = Space(load_space_program(), clock=lambda: 1000)
    assert submit(space, "claim", "claim", ["reserved"])[0]["status"] == "ok"
    assert submit(space, "saved", "out", ["saved", 7])[0]["status"] == "ok"
    for value in INVALID_LEASES + [0]:
        result = submit(space, "bad", "event", ["topic"], lease=value)
        assert result[0]["status"].startswith("error:")
        assert not space.engine.failure
        assert not space.routes
        assert not space.engine.facts("Request")
    assert len(space.engine.facts("Writer")) == 1
    assert submit(space, "read", "rd", ["saved", 7])[0]["tuple"] == ["saved", 7]
    assert submit(space, "write", "out", ["next", 8])[0]["status"] == "ok"
    assert submit(space, "take", "in", ["next", 8])[0]["tuple"] == ["next", 8]


def test_native_boundaries_and_existing_ten_minute_cap():
    space = Space(load_space_program(), clock=lambda: MAX_INTEGER - MAX_LEASE)
    for rid, lease in [("minimum", 1), ("maximum", MAX_INTEGER)]:
        result = submit(space, rid, "event", [rid], lease=lease)[0]
        assert result["status"] == "ok"
        assert result["tuple"][1] == MAX_INTEGER - MAX_LEASE + min(lease, MAX_LEASE)
    assert checked_timeout(0) == 0
    assert checked_timeout(MAX_TIMEOUT) == MAX_TIMEOUT


@pytest.mark.parametrize("clock", [MAX_INTEGER, MAX_INTEGER + 1, -1, True, float("inf")])
def test_invalid_clock_or_derived_deadline_rejected_before_allocation(clock):
    space = Space(load_space_program(), clock=lambda: clock)
    assert submit(space, "bad", "event", ["topic"], lease=1)[0]["status"].startswith("error:")
    assert not space.routes
    assert not space.engine.failure
    assert not space.engine.facts("Request")


def test_rest_websocket_and_notification_timeout_reject_invalid_numbers():
    async def body(url, space):
        async with aiohttp.ClientSession() as client:
            for value in INVALID_LEASES + [0]:
                async with client.post(url + "/v1/event", json={
                        "client": "alice", "tuple": ["topic"], "lease": value}) as response:
                    assert response.status == 400
                    assert (await response.json())["status"].startswith("error:")
            for value in INVALID_TIMEOUTS:
                for endpoint in ("in", "events"):
                    async with client.post(url + "/v1/" + endpoint, json={
                            "client": "alice", "pattern": ["missing"], "timeout": value}) as response:
                        assert response.status == 400
            ws = await client.ws_connect(url + "/v1/ws?client=alice")
            for value in INVALID_LEASES + [0]:
                await ws.send_json({"id": "bad", "op": "event", "tuple": ["topic"], "lease": value})
                assert (await ws.receive_json())["status"].startswith("error:")
            await ws.send_json({"id": "ok", "op": "out", "tuple": ["saved", 1]})
            assert (await ws.receive_json())["status"] == "ok"
            await ws.close()
            assert not space.engine.failure
            assert not space.engine.facts("Request")
            assert not space.waiting()
            assert not space.subscriptions()
            async with client.post(url + "/v1/s/other/out", json={"tuple": ["other"]}) as response:
                assert (await response.json())["status"] == "ok"
    run(with_server(body))
