# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Wire component limits remain valid after authenticated client scoping."""
import asyncio
from urllib.parse import quote

import aiohttp
import pytest

from linda.identifiers import SCOPED_CLIENT_BYTES
from linda.keys import KeyTable, digest
from linda.server import start
from test_linda import run

KEY = "synthetic-scoped-identifiers-key"
HOLDER = "h" * 64
AUTH = {"Authorization": "Bearer " + KEY}


@pytest.mark.parametrize("transport,client", [
    ("rest", "c" * 64), ("native", "c" * 64), ("browser", "c" * 64),
    ("rest", "c" * 128), ("native", "c" * 128),
    ("rest", "é" * 64), ("native", "é" * 64),
], ids=["rest-64", "native-64", "browser-64", "rest-128", "native-128", "rest-utf8", "native-utf8"])
def test_maximum_components_roundtrip(transport, client):
    async def go():
        keys = KeyTable([{"name": HOLDER, "sha256": digest(KEY), "spaces": ["a"]}])
        runner, url, spaces = await start(keys=keys)
        try:
            async with aiohttp.ClientSession() as session:
                base = url + "/v1/s/a"
                if transport == "rest":
                    async with session.post(base + "/out", headers=AUTH,
                            json={"client": client, "rid": "r" * 128, "tuple": ["boundary"]}) as response:
                        assert response.status == 200
                        assert (await response.json())["status"] == "ok"
                    async with session.post(base + "/rdp", headers=AUTH,
                            json={"client": client, "rid": "r" * 129, "pattern": ["boundary"]}) as response:
                        assert "request identifiers must fit 128 bytes" in (await response.json())["status"]
                else:
                    headers = AUTH
                    if transport == "browser":
                        async with session.post(base + "/ws-ticket", headers={**AUTH, "Origin": url},
                                                json={"client": client}) as response:
                            assert response.status == 200
                            cookie = next(iter(response.cookies.values()))
                        assert not spaces.by_name
                        headers = {"Cookie": cookie.key + "=" + cookie.value, "Origin": url}
                    async with session.ws_connect(base + "/ws?client=" + quote(client), headers=headers) as ws:
                        await ws.send_json({"id": "r" * 128, "op": "out", "tuple": ["boundary"]})
                        assert (await ws.receive_json())["status"] == "ok"
                        await ws.send_json({"id": "r" * 129, "op": "rdp", "pattern": ["boundary"]})
                        assert "request identifiers must fit 128 bytes" in (await ws.receive_json())["status"]
                scoped = HOLDER + ":" + client
                assert len(scoped.encode()) <= SCOPED_CLIENT_BYTES
                assert set(spaces.by_name["a"].usage["owners"]) == {HOLDER}
        finally:
            await runner.cleanup()
    run(go(), timeout=60)


def test_oversized_raw_clients_rejected_before_allocation():
    async def go():
        keys = KeyTable([{"name": HOLDER, "sha256": digest(KEY), "spaces": ["a"]}])
        runner, url, spaces = await start(keys=keys)
        try:
            async with aiohttp.ClientSession() as session:
                base = url + "/v1/s/a"
                for client in ("c" * 129, "é" * 65, "\ud800"):
                    async with session.post(base + "/out", headers=AUTH,
                                            json={"client": client, "tuple": ["unused"]}) as response:
                        assert response.status == 400
                with pytest.raises(aiohttp.WSServerHandshakeError) as exc:
                    await session.ws_connect(base + "/ws?client=" + "c" * 129, headers=AUTH)
                assert exc.value.status == 400
                async with session.post(base + "/ws-ticket", headers={**AUTH, "Origin": url},
                                        json={"client": "c" * 65}) as response:
                    assert response.status == 400
                assert not spaces.by_name
        finally:
            await runner.cleanup()
    run(go(), timeout=60)
