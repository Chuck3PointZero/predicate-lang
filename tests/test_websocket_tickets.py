# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import asyncio
import logging
import ssl
import subprocess
from urllib.parse import urlencode

import aiohttp
import pytest

from linda.auth import Tickets
from linda.keys import KeyTable, digest
from linda.server import start
from test_linda import run


KEY = "synthetic-ticket-review-key"


def table():
    return KeyTable([{"name": "alice", "sha256": digest(KEY), "spaces": ["a", "b"]}])


def test_tickets_are_scoped_expiring_single_use_and_bounded():
    now = [0]
    keys = table()
    grant = keys.lookup(KEY)
    store = Tickets(clock=lambda: now[0], ttl=10, capacity=2, per_key=2)
    value = store.issue(digest(KEY), grant, "a", "browser", "https://host")
    assert value not in store.pending and KEY not in repr(store.pending)
    def take(**kwargs):
        return store.take(value, keys=keys, **{"space": "a", "client": "browser", "origin": "https://host", **kwargs})
    assert take(space="b") is None
    assert take(client="other") is None
    assert take(origin="https://evil") is None
    assert take() is not None
    assert take() is None
    value = store.issue(digest(KEY), grant, "a", "browser", "https://host")
    now[0] = 10
    assert take() is None
    store.issue(digest(KEY), grant, "a", "one", "https://host")
    store.issue(digest(KEY), grant, "b", "two", "https://host")
    with pytest.raises(ValueError, match="capacity"):
        store.issue(digest(KEY), grant, "a", "three", "https://host")
    now[0] = 20
    store.issue(digest(KEY), grant, "a", "free", "https://host")


def test_ticket_revocation_and_key_replacement():
    keys = table()
    store = Tickets()
    value = store.issue(digest(KEY), keys.lookup(KEY), "a", "client", "https://host")
    keys.revoke("alice")
    assert store.take(value, keys=keys, space="a", client="client", origin="https://host") is None
    keys.replace([{"name": "alice", "sha256": digest("new-key"), "spaces": ["a"]}])
    assert keys.lookup(KEY) is None
    assert keys.lookup("new-key").name == "alice"


async def mint(session, url, space="a", client="browser"):
    async with session.post(url + f"/v1/s/{space}/ws-ticket", headers={
            "Authorization": "Bearer " + KEY, "Origin": url}, json={"client": client}) as response:
        assert response.status == 200
        assert response.headers["Cache-Control"] == "no-store"
        cookie = next(iter(response.cookies.values()))
        assert cookie["httponly"] and cookie["secure"] and cookie["samesite"] == "Strict"
        assert cookie["path"] == f"/v1/s/{space}/ws"
        assert cookie.value not in await response.text()
        return {"Cookie": cookie.key + "=" + cookie.value, "Origin": url}, cookie.value


def test_ticket_browser_flow_replay_scope_and_no_unauthorized_allocation():
    async def body():
        runner, url, spaces = await start(keys=table())
        try:
            async with aiohttp.ClientSession() as session:
                headers, _ = await mint(session, url)
                assert not spaces.by_name  # minting has not created a native engine
                for path in ("/v1/s/b/ws?client=browser", "/v1/s/a/ws?client=other"):
                    with pytest.raises(aiohttp.WSServerHandshakeError):
                        await session.ws_connect(url + path, headers=headers)
                assert not spaces.by_name
                ws = await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers=headers)
                await ws.send_json({"id": "1", "op": "out", "tuple": ["browser", 1]})
                assert (await ws.receive_json())["status"] == "ok"
                await ws.close()
                with pytest.raises(aiohttp.WSServerHandshakeError) as error:
                    await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers=headers)
                assert error.value.status == 401
        finally:
            await runner.cleanup()
    run(body())


def test_simultaneous_redemption_succeeds_once_and_capacity_is_bounded():
    async def body():
        runner, url, _ = await start(keys=table(), ticket_capacity=1, tickets_per_key=1)
        try:
            async with aiohttp.ClientSession() as session:
                headers, _ = await mint(session, url)
                async with session.post(url + "/v1/s/a/ws-ticket", headers={
                        "Authorization": "Bearer " + KEY, "Origin": url}, json={"client": "another"}) as response:
                    assert response.status == 429
                results = await asyncio.gather(*(session.ws_connect(
                    url + "/v1/s/a/ws?client=browser", headers=headers) for _ in range(2)), return_exceptions=True)
                good = [r for r in results if isinstance(r, aiohttp.ClientWebSocketResponse)]
                assert len(good) == 1
                assert sum(isinstance(r, aiohttp.WSServerHandshakeError) for r in results) == 1
                await good[0].close()
        finally:
            await runner.cleanup()
    run(body())


def test_query_keys_rejected_and_logs_omit_primary_keys_and_tickets(caplog):
    async def body():
        runner, url, spaces = await start(keys=table())
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url + "/v1/s/a/tuples?" + urlencode({"access_token": KEY})) as response:
                    assert response.status == 400
                assert not spaces.by_name
                headers, value = await mint(session, url)
                ws = await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers=headers)
                await ws.close()
                assert KEY not in caplog.text
                assert value not in caplog.text
                assert "access_token" not in caplog.text
        finally:
            await runner.cleanup()
    with caplog.at_level(logging.INFO, logger="aiohttp.access"):
        run(body())


@pytest.mark.parametrize("cause", ["revoke", "lifetime"])
def test_live_idle_connections_close_on_revocation_or_lifetime(cause):
    async def body():
        keys = table()
        runner, url, spaces = await start(keys=keys, tick_interval=0.01,
                                          ws_session_ttl=0.1 if cause == "lifetime" else 3600)
        try:
            async with aiohttp.ClientSession() as session:
                ws = await session.ws_connect(url + "/v1/s/a/ws?client=worker",
                                               headers={"Authorization": "Bearer " + KEY})
                if cause == "revoke":
                    keys.revoke("alice")
                message = await asyncio.wait_for(ws.receive(), 2)
                assert message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
                await ws.close()
        finally:
            await runner.cleanup()
    run(body())


def test_foreign_browser_origin_rejected_before_engine_or_ticket_allocation():
    async def body():
        runner, url, spaces = await start(keys=table())
        try:
            async with aiohttp.ClientSession() as session:
                headers = {"Authorization": "Bearer " + KEY, "Origin": "https://evil.invalid"}
                async with session.post(url + "/v1/s/a/ws-ticket", headers=headers, json={"client": "browser"}) as response:
                    assert response.status == 403
                with pytest.raises(aiohttp.WSServerHandshakeError) as error:
                    await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers=headers)
                assert error.value.status == 403
                assert not spaces.by_name
        finally:
            await runner.cleanup()
    run(body())


def test_https_cookie_jar_performs_ticket_handshake_without_manual_cookie_headers(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    context = ssl.create_default_context(cafile=str(cert))
    async def body():
        runner, url, _ = await start(keys=table(), cert=str(cert), key=str(key))
        try:
            # unsafe only allows a cookie on the loopback IP; TLS remains verified.
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True),
                    connector=aiohttp.TCPConnector(ssl=context)) as session:
                await mint(session, url)
                ws = await session.ws_connect(url + "/v1/s/a/ws?client=browser", headers={"Origin": url})
                await ws.send_json({"id": "tls", "op": "out", "tuple": ["secure-cookie"]})
                assert (await ws.receive_json())["status"] == "ok"
                await ws.close()
        finally:
            await runner.cleanup()
    run(body())
