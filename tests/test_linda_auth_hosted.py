# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Authentication together with hosted limits.

WebSocket handshake tickets (credential handling) and the resource work (admission budgets) were built
and tested apart; this checks them on one server.
"""
import asyncio
import time

import aiohttp
import pytest

from linda.keys import KeyTable, digest
from linda.server import start
from test_linda import run

KEY = "synthetic-hosted-review-key"
HEADERS = {"Authorization": "Bearer " + KEY}


def table():
    return KeyTable([{"name": "alice", "sha256": digest(KEY), "spaces": ["a"]}])


def served(body, keys=None, **kw):
    async def go():
        k = keys or table()
        runner, url, spaces = await start(keys=k, **kw)
        try:
            await body(url, spaces, k)
        finally:
            await asyncio.wait_for(runner.cleanup(), 20)
    run(go(), timeout=90)


def test_rest_credentials_and_a_round_trip_through_the_server():
    async def body(url, spaces, keys):
        async with aiohttp.ClientSession() as s:
            tup = {"client": "c", "tuple": ["x", 1]}
            async with s.post(url + "/v1/s/a/out", json=tup) as r:
                assert r.status == 401
            async with s.post(url + "/v1/s/b/out", json=tup, headers=HEADERS) as r:
                assert r.status == 403
            async with s.post(url + "/v1/s/a/out?access_token=" + KEY, json=tup) as r:
                assert r.status == 400                     # URL credentials are refused
            assert not spaces.by_name                      # none of that allocated a space
            async with s.post(url + "/v1/s/a/out", json=tup, headers=HEADERS) as r:
                assert r.status == 200 and (await r.json())["status"] == "ok"
            async with s.post(url + "/v1/s/a/rd", json={"client": "c", "pattern": ["x", {"?": "int"}]},
                              headers=HEADERS) as r:
                assert (await r.json())["tuple"] == ["x", 1]
            assert set(spaces.by_name) == {"a"}
    served(body)


def test_minting_a_ticket_allocates_no_space_and_the_ticket_is_single_use():
    async def body(url, spaces, keys):
        async with aiohttp.ClientSession() as s:
            async with s.post(url + "/v1/s/a/ws-ticket", headers={**HEADERS, "Origin": url},
                              json={"client": "browser"}) as r:
                assert r.status == 200
                cookie = next(iter(r.cookies.values()))
            assert not spaces.by_name                      # no engine for a ticket
            hs = {"Cookie": cookie.key + "=" + cookie.value, "Origin": url}
            ws = await s.ws_connect(url + "/v1/s/a/ws?client=browser", headers=hs)
            await ws.send_json({"id": "1", "op": "out", "tuple": ["browser", 7]})
            assert (await ws.receive_json())["status"] == "ok"
            await ws.close()
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await s.ws_connect(url + "/v1/s/a/ws?client=browser", headers=hs)
            assert e.value.status == 401                   # replay
    served(body)


def test_a_header_authenticated_socket_works_and_revocation_closes_it():
    async def body(url, spaces, keys):
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(url + "/v1/s/a/ws?client=w", headers=HEADERS)
            await ws.send_json({"id": "1", "op": "out", "tuple": ["w", 2]})
            assert (await ws.receive_json())["status"] == "ok"
            await ws.send_json({"id": "1", "op": "rd", "pattern": ["w", {"?": "int"}]})
            reply = await ws.receive_json()
            assert reply["status"] == "ok" and reply["tuple"] == ["w", 2]
            keys.revoke("alice")
            msg = await asyncio.wait_for(ws.receive(), 10)
            assert msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED)
    served(body)


def test_the_frame_size_cap_applies_to_an_authenticated_socket():
    async def body(url, spaces, keys):
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(url + "/v1/s/a/ws?client=big", headers=HEADERS, max_msg_size=0)
            limit = spaces.quotas.limits.request_bytes
            await ws.send_str("x" * (limit + 5000))
            msg = await asyncio.wait_for(ws.receive(), 10)
            assert msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED)
    served(body)


def test_shutdown_is_prompt_with_an_authenticated_socket_open():
    async def go():
        runner, url, spaces = await start(keys=table())
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(url + "/v1/s/a/ws?client=w", headers=HEADERS)
            await ws.send_json({"id": "1", "op": "out", "tuple": ["w", 3]})
            assert (await ws.receive_json())["status"] == "ok"
            started = time.monotonic()
            await asyncio.wait_for(runner.cleanup(), 20)
            assert time.monotonic() - started < 15
    run(go(), timeout=90)
