# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import asyncio
import json
import re

import aiohttp
import pytest

from linda.audit import SecurityAudit
from linda.keys import KeyTable, digest
from linda.server import start
from predicate.runtime.engine import PredRuntimeError
from test_linda import run


SECRET = "synthetic-key-never-log-this"


def keys(audit):
    return KeyTable([{"name": "alice", "sha256": digest(SECRET), "spaces": ["a"]}], audit=audit)


def assert_schema(event):
    assert set(event) == {"version", "event", "timestamp", "actor", "space", "subject", "outcome",
                          "reason", "correlation", "suppressed", "sink_failures"}
    assert event["version"] == 1
    assert event["timestamp"].endswith("+00:00")
    assert re.fullmatch(r"[0-9a-f]{32}", event["correlation"])
    assert len(json.dumps(event)) < 1024


def test_event_schema_bounds_and_fixed_cardinality():
    records, now = [], [0]
    audit = SecurityAudit(records.append, per_second=2, clock=lambda: now[0])
    audit.emit("authentication", reason="invalid_credentials", outcome="failure", actor="bad\nactor",
               space="x" * 65, correlation="attacker request id")
    for n in range(5):
        audit.emit("authentication", reason="invalid_credentials", outcome="failure", actor=f"unknown-{n}")
    assert len(records) == 2 and audit.suppressed == 4
    assert records[0]["actor"] == records[0]["space"] == "unknown"
    now[0] = 1
    audit.flush()
    assert records[-1]["event"] == "suppression" and records[-1]["suppressed"] == 4
    assert audit.suppressed == 0
    for record in records:
        assert_schema(record)
    with pytest.raises(ValueError, match="unknown security audit"):
        audit.emit("attacker", reason="arbitrary", outcome="failure")


def test_sink_failure_is_bounded_observable_and_does_not_log_exception_text():
    now, records = [0], []
    def failing(_record):
        raise RuntimeError(SECRET)
    audit = SecurityAudit(failing, per_second=1, clock=lambda: now[0])
    audit.emit("authentication", reason="accepted", outcome="success")
    assert audit.sink_failures == 1
    audit.sink = records.append
    now[0] = 1
    audit.flush()
    assert records[0]["sink_failures"] == 1
    assert records[0]["reason"] == "sink_failed"
    assert SECRET not in json.dumps(records)
    assert audit.sink_failures == 0


def test_grant_changes_are_audited_without_digests_or_invalid_entry_text():
    records = []
    table = keys(SecurityAudit(records.append))
    bad = [{"name": "alice", "sha256": digest(SECRET), "spaces": ["a"]}] * 2
    with pytest.raises(ValueError):
        table.replace(bad)
    assert table.lookup(SECRET) is not None
    table.revoke("alice")
    table.replace([{"name": "bob", "sha256": digest("new-synthetic-key"), "spaces": ["a"]}])
    assert [(r["event"], r["outcome"]) for r in records] == [
        ("grants_replaced", "failure"), ("grant_revoked", "success"), ("grants_replaced", "success")]
    assert records[1]["subject"] == "alice"
    assert SECRET not in json.dumps(records) and digest(SECRET) not in json.dumps(records)


def test_auth_decisions_ticket_rejection_and_session_revocation_have_safe_correlation():
    async def body():
        records = []
        audit = SecurityAudit(records.append)
        table = keys(audit)
        runner, url, _spaces = await start(keys=table, tick_interval=0.01)
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url + "/v1/s/a/out", json={"tuple": [SECRET]},
                        headers={"Authorization": "Bearer " + SECRET, "X-Request-ID": SECRET}) as response:
                    assert response.status == 200
                    correlation = response.headers["X-Request-ID"]
                    assert correlation != SECRET
                success = next(r for r in records if r["reason"] == "accepted")
                assert success["correlation"] == correlation
                assert success["actor"] == "alice" and success["space"] == "a"
                async with session.post(url + "/v1/s/a/out", json={"tuple": [SECRET]}) as response:
                    assert response.status == 401
                    failure_id = response.headers["X-Request-ID"]
                failure = next(r for r in records if r["correlation"] == failure_id)
                assert failure["actor"] == failure["space"] == "unknown"
                async with session.post(url + "/v1/s/not-granted/out", json={"tuple": [SECRET]},
                        headers={"Authorization": "Bearer " + SECRET}) as response:
                    assert response.status == 403
                cookie = "linda_ws_" + digest("browser")[:16]
                with pytest.raises(aiohttp.WSServerHandshakeError):
                    await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers={
                        "Origin": url, "Cookie": cookie + "=synthetic-raw-ticket"})
                with pytest.raises(aiohttp.WSServerHandshakeError):
                    await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers={
                        "Origin": "https://wrong.example", "Authorization": "Bearer " + SECRET})
                ws = await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers={
                    "Authorization": "Bearer " + SECRET})
                handshake = ws._response.headers["X-Request-ID"]
                table.revoke("alice")
                await asyncio.wait_for(ws.receive(), 2)
                await ws.close()
                closed = [r for r in records if r["event"] == "session_closed"]
                assert len(closed) == 1
                assert closed[0]["reason"] == "revoked" and closed[0]["correlation"] == handshake
                assert closed[0]["actor"] == "alice" and closed[0]["space"] == "a"
            assert any(r["reason"] == "space_denied" for r in records)
            assert any(r["event"] == "ticket_rejected" for r in records)
            assert any(r["reason"] == "origin_denied" for r in records)
            for record in records:
                assert_schema(record)
            encoded = json.dumps(records)
            for value in (SECRET, digest(SECRET), "synthetic-raw-ticket", "not-granted", "https://wrong.example"):
                assert value not in encoded
        finally:
            await runner.cleanup()
    run(body())


def test_fault_and_administrative_recovery_are_audited(monkeypatch):
    async def body():
        records = []
        audit = SecurityAudit(records.append)
        runner, url, spaces = await start(keys=keys(audit))
        try:
            async with aiohttp.ClientSession(headers={"Authorization": "Bearer " + SECRET}) as session:
                async def post(value):
                    async with session.post(url + "/v1/s/a/out", json={"tuple": [value]}) as response:
                        return await response.json(), response.headers["X-Request-ID"]
                assert (await post("saved"))[0]["status"] == "ok"
                space = spaces.get("a")
                saved = list(space.records()["Tuple"])
                def fail(*args, **kwargs):
                    raise PredRuntimeError(SECRET)
                monkeypatch.setattr(space.engine, "hook", fail)
                failed, request_id = await post("ordinary-operation")
                assert failed["status"].startswith("error:")
                fault = next(r for r in records if r["event"] == "space_fault")
                assert fault["correlation"] == request_id and fault["actor"] == "alice"
                with pytest.raises(Exception):
                    space.recover([{"unknown": SECRET}])
                space.recover(saved, actor="operator")
                recoveries = [r for r in records if r["event"] == "administrative_recovery"]
                assert [r["outcome"] for r in recoveries] == ["attempted", "failure", "attempted", "success"]
                assert recoveries[0]["correlation"] == recoveries[1]["correlation"]
                assert recoveries[2]["correlation"] == recoveries[3]["correlation"]
                assert recoveries[-1]["actor"] == "operator"
                assert SECRET not in json.dumps(records)
        finally:
            await runner.cleanup()
    run(body())


def test_broken_sink_does_not_change_authorization_or_successful_operation():
    async def body():
        def fail(_record):
            raise RuntimeError("sink unavailable")
        audit = SecurityAudit(fail)
        runner, url, _spaces = await start(keys=keys(audit))
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url + "/v1/s/a/out", json={"tuple": ["normal"]},
                        headers={"Authorization": "Bearer " + SECRET}) as response:
                    assert response.status == 200 and (await response.json())["status"] == "ok"
                async with session.post(url + "/v1/s/a/out", json={"tuple": ["normal"]}) as response:
                    assert response.status == 401
            assert audit.sink_failures >= 2
        finally:
            await runner.cleanup()
    run(body())


def test_default_sink_emits_one_parseable_json_record(caplog):
    caplog.set_level("INFO", logger="linda.security")
    SecurityAudit().emit("authentication", reason="invalid_credentials", outcome="failure",
                         actor="bad\nactor", subject=SECRET + "\n")
    records = [r for r in caplog.records if r.name == "linda.security"]
    assert len(records) == 1
    record = json.loads(records[0].message)
    assert_schema(record)
    assert record["actor"] == record["subject"] == "unknown"
    assert SECRET not in records[0].message


def test_session_expiry_emits_one_audit_event():
    async def body():
        records = []
        runner, url, _spaces = await start(keys=keys(SecurityAudit(records.append)),
                                           tick_interval=0.01, ws_session_ttl=0.05)
        try:
            async with aiohttp.ClientSession() as session:
                ws = await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers={
                    "Authorization": "Bearer " + SECRET})
                await asyncio.wait_for(ws.receive(), 2)
                await ws.close()
            closed = [r for r in records if r["event"] == "session_closed"]
            assert len(closed) == 1 and closed[0]["reason"] == "expired"
        finally:
            await runner.cleanup()
    run(body())
