# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Validate the production boundary before binding; exercise valid deployments."""
import asyncio
import shutil
import ssl
import subprocess
import sys

import aiohttp
import pytest

from linda import KeyTable, digest
from linda.deployment import https_origin
from linda.limits import Limits
from linda.server import main, start
from test_linda import run


KEY = "synthetic-production-profile-key"


def table():
    return KeyTable([{"name": "alice", "sha256": digest(KEY), "spaces": ["default"]}])


def invalid_digest_table():
    keys = table()
    keys.by_digest = {"invalid": next(iter(keys.by_digest.values()))}
    return keys


@pytest.mark.parametrize("change,match", [
    ({"keys": None}, "nonempty valid KeyTable"),
    ({"trusted_proxy": "false"}, "explicit boolean"),
    ({"keys": KeyTable([])}, "nonempty valid KeyTable"),
    ({"keys": invalid_digest_table()}, "valid SHA-256"),
    ({"keys": KeyTable([{"name": "alice", "sha256": digest(KEY), "spaces": []}])}, "nonempty grants"),
    ({"trusted_proxy": False}, "requires --cert/--key TLS"),
    ({"host": "0.0.0.0"}, "loopback listener"),
    ({"public_origin": None}, "public_origin"),
    ({"public_origin": "http://example.com"}, "canonical HTTPS origin"),
    ({"public_origin": "https://user:pass@example.com"}, "canonical HTTPS origin"),
    ({"allowed_origins": ["http://extra.example.com"]}, "canonical HTTPS origin"),
])
def test_invalid_production_configuration_fails_before_binding(change, match, monkeypatch):
    async def forbidden_start(_site):
        pytest.fail("invalid production configuration reached listener binding")
    monkeypatch.setattr("linda.server.web.TCPSite.start", forbidden_start)
    config = dict(profile="production", keys=table(),
                  trusted_proxy=True, public_origin="https://linda.example.com")
    config.update(change)
    with pytest.raises(ValueError, match=match):
        run(start(**config))


def test_mutated_limits_are_revalidated_before_binding(monkeypatch):
    limits = Limits()
    limits.send_timeout = float("inf")
    async def forbidden_start(_site):
        pytest.fail("invalid limits reached listener binding")
    monkeypatch.setattr("linda.server.web.TCPSite.start", forbidden_start)
    with pytest.raises(ValueError, match="positive and finite"):
        run(start(profile="production", keys=table(), limits=limits,
                  trusted_proxy=True, public_origin="https://linda.example.com"))


@pytest.mark.parametrize("origin", ["https://example.com/", "https://example.com/path",
    "https://example.com?query", "https://example.com#fragment", "https://example.com:0",
    "https://example.com:99999", "https://example.com\r\n", "https://"])
def test_public_origin_is_not_an_arbitrary_url(origin):
    with pytest.raises(ValueError, match="canonical HTTPS origin"):
        https_origin(origin)


def test_proxy_profile_authenticates_rest_ws_and_ignores_forwarded_headers():
    async def body():
        limits = Limits()
        runner, url, spaces = await start(profile="production", keys=table(),
            trusted_proxy=True, public_origin="https://linda.example.com", limits=limits)
        try:
            assert spaces.quotas.limits is not limits
            async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {KEY}"}) as session:
                async with session.post(url + "/v1/out", json={"tuple": ["value"]}) as response:
                    assert response.status == 200 and (await response.json())["status"] == "ok"
                async with session.ws_connect(url + "/v1/ws?client=reader",
                        headers={"Origin": "https://linda.example.com"}) as ws:
                    await ws.send_json({"id": "one", "op": "rdp", "tuple": ["value"]})
                    assert (await ws.receive_json())["tuple"] == ["value"]
                with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
                    await session.ws_connect(url + "/v1/ws?client=reader", headers={
                        "Origin": "https://other.example.com", "Forwarded": "proto=https;host=other.example.com",
                        "X-Forwarded-Proto": "https", "X-Forwarded-Host": "other.example.com"})
                assert refused.value.status == 403
            async with aiohttp.ClientSession() as session:
                async with session.post(url + "/v1/out", json={"tuple": ["value"]}) as response:
                    assert response.status == 401
        finally:
            await runner.cleanup()
    run(body())


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_direct_tls_production_supports_authenticated_rest_and_websocket(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    async def body():
        runner, url, _spaces = await start(profile="production", keys=table(),
                                          cert=str(cert), key=str(key))
        try:
            ctx = ssl.create_default_context(cafile=str(cert))
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx),
                    headers={"Authorization": f"Bearer {KEY}"}) as session:
                async with session.post(url + "/v1/out", json={"tuple": ["tls"]}) as response:
                    assert (await response.json())["status"] == "ok"
                async with session.ws_connect(url + "/v1/ws?client=tls") as ws:
                    await ws.send_json({"id": "tls", "op": "rdp", "tuple": ["tls"]})
                    assert (await ws.receive_json())["tuple"] == ["tls"]
        finally:
            await runner.cleanup()
    run(body())


def test_cli_rejects_missing_production_authentication():
    result = subprocess.run([sys.executable, "-m", "linda", "serve", "--profile", "production"],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert "production requires a nonempty valid KeyTable" in result.stderr
    assert "listening" not in result.stdout


def test_cli_passes_explicit_production_options(monkeypatch):
    received = {}
    async def capture(*args, **kwargs):
        received.update(kwargs)
        raise KeyboardInterrupt
    monkeypatch.setattr("linda.server.start", capture)
    main(["--profile", "production", "--keys", "keys.json",
          "--trusted-proxy", "--public-origin", "https://linda.example.com"])
    assert received == {"keys": "keys.json", "profile": "production",
                        "trusted_proxy": True, "public_origin": "https://linda.example.com"}
