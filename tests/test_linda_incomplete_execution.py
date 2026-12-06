# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

from dataclasses import replace

import aiohttp
import pytest

from linda.server import Space, load_space_program
from predicate.runtime.engine import PredRuntimeError
from test_failure_containment import call
from test_linda import run, with_server


def incomplete_after_real_hook(space, monkeypatch, mode="budget"):
    original = space.engine.hook
    def hook(*args, **kwargs):
        result = original(*args, **kwargs)
        result.run = replace(result.run, budget_hit=mode == "budget",
                             halted="test halt" if mode == "halt" else None,
                             quiescent=False)
        return result
    monkeypatch.setattr(space.engine, "hook", hook)


def test_real_one_firing_budget_gives_explicit_error_and_contains_space():
    space = Space(load_space_program())
    assert call(space, "a", "saved", "out", ["saved", 1])["status"] == "ok"
    assert call(space, "a", "claim", "claim", ["reserved"])["status"] == "ok"
    committed = [dict(f.slots) for f in space.engine.facts("Tuple")]
    normal_budget = space.engine.p.budget
    space.engine.p.budget = 1
    response = call(space, "a", "limited", "out", ["partial", 2])
    assert "rule budget exhausted" in response["status"]
    assert space.engine.failure
    assert not space.routes
    assert not space.engine.facts("Request")
    assert not space.engine._pending
    assert ["saved", 1] in space.tuples()
    assert len(space.engine.facts("Writer")) == 1
    assert call(space, "a", "refused", "out", ["refused"])["status"].startswith("error:")
    space.engine.p.budget = normal_budget
    space.recover(committed)
    assert space.tuples() == [["saved", 1]]
    assert len(space.engine.facts("Writer")) == 1
    assert call(space, "a", "after", "out", ["after"])["status"] == "ok"


@pytest.mark.parametrize("mode", ["budget", "halt", "incomplete"])
def test_partial_success_output_is_not_sent_as_success(mode, monkeypatch):
    space = Space(load_space_program())
    incomplete_after_real_hook(space, monkeypatch, mode)
    response = call(space, "a", "partial", "out", ["committed", 7])
    assert response["status"].startswith("error: space faulted:")
    # State committed before the incomplete result is retained; no rollback claim.
    assert space.tuples() == [["committed", 7]]
    assert not space.routes


def test_tick_incomplete_result_errors_pending_routes_and_quarantines_waits(monkeypatch):
    space = Space(load_space_program(), clock=lambda: 0)
    assert call(space, "a", "sub", "event", ["topic"])["status"].startswith("error:")
    from linda.wire import to_fields
    fields, args = to_fields(["topic"])
    replies = []
    for send, payload in space.submit("a", "sub", "event", fields=fields, args=args,
                                      lease=1000, send=replies.append):
        send(payload)
    pending = []
    assert not space.submit("a", "waiting", "in", fields=fields, args=args, send=pending.append)
    incomplete_after_real_hook(space, monkeypatch)
    for send, payload in space.tick():
        send(payload)
    assert len(pending) == 1 and pending[0]["status"].startswith("error:")
    assert not space.routes
    assert space.engine.failure
    assert space.tick() == []


def test_incomplete_recovery_never_replaces_quarantined_engine(monkeypatch):
    space = Space(load_space_program())
    assert call(space, "a", "saved", "out", ["saved"])["status"] == "ok"
    tuples = [dict(f.slots) for f in space.engine.facts("Tuple")]
    original = space.engine
    original.failure = "operator reconciliation required"
    from predicate.runtime.engine import Engine
    run_original = Engine.run
    def incomplete(engine, *args, **kwargs):
        result = run_original(engine, *args, **kwargs)
        return replace(result, quiescent=False, budget_hit=True)
    monkeypatch.setattr(Engine, "run", incomplete)
    with pytest.raises(PredRuntimeError, match="recovery did not reach quiescence"):
        space.recover(tuples)
    assert space.engine is original
    assert space.tuples() == [["saved"]]


@pytest.mark.parametrize("transport", ["rest", "ws"])
def test_network_incomplete_request_has_one_error_and_other_space_works(transport, monkeypatch):
    async def body(url, space):
        incomplete_after_real_hook(space, monkeypatch)
        async with aiohttp.ClientSession() as session:
            if transport == "rest":
                async with session.post(url + "/v1/out", json={"tuple": ["partial"]}) as response:
                    assert (await response.json())["status"].startswith("error: space faulted:")
            else:
                ws = await session.ws_connect(url + "/v1/ws?client=a")
                await ws.send_json({"id": "partial", "op": "out", "tuple": ["partial"]})
                reply = await ws.receive_json()
                assert reply["id"] == "partial"
                assert reply["status"].startswith("error: space faulted:")
                await ws.close()
            assert not space.routes
            async with session.post(url + "/v1/s/other/out", json={"tuple": ["other"]}) as response:
                assert (await response.json())["status"] == "ok"
    run(with_server(body))
