# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import asyncio

import aiohttp
import pytest

from test_linda import run, with_server


async def request(client, url, op, **body):
    async with client.post(url + "/v1/" + op, json=body) as response:
        assert response.status == 200
        return await response.json()


async def barrier(ws):
    await ws.send_json({"id": "barrier", "op": "rdp", "pattern": ["absent"]})
    assert (await ws.receive_json())["id"] == "barrier"


async def disconnected(space, remaining=0):
    async with asyncio.timeout(2):
        while space.connections != remaining:
            await asyncio.sleep(0)


@pytest.mark.parametrize("close_original", [False, True])
def test_duplicate_does_not_lose_original_tracking(close_original):
    async def body(url, space):
        async with aiohttp.ClientSession() as client:
            ws = await client.ws_connect(url + "/v1/ws?client=worker")
            await ws.send_json({"id": "pending", "op": "in", "pattern": ["later"]})
            await barrier(ws)
            original = space.routes[("worker", "pending")]
            await ws.send_json({"id": "pending", "op": "rdp", "pattern": ["absent"]})
            assert (await ws.receive_json())["status"].startswith("error:")
            assert space.routes[("worker", "pending")] is original
            if close_original:
                await ws.close()
                await disconnected(space)
                assert not space.waiting()
                assert not space.routes
            await request(client, url, "out", tuple=["later"])
            if close_original:
                assert (await request(client, url, "rdp", pattern=["later"]))["tuple"] == ["later"]
            else:
                reply = await ws.receive_json()
                assert reply["id"] == "pending" and reply["tuple"] == ["later"]
                await ws.close()
                await disconnected(space)
                assert not space.routes
    run(with_server(body))


def test_duplicate_from_other_connection_cannot_cancel_original_wait():
    async def body(url, space):
        async with aiohttp.ClientSession() as client:
            first = await client.ws_connect(url + "/v1/ws?client=worker")
            second = await client.ws_connect(url + "/v1/ws?client=worker")
            await first.send_json({"id": "pending", "op": "in", "pattern": ["later"]})
            await barrier(first)
            await second.send_json({"id": "pending", "op": "in", "pattern": ["later"]})
            assert (await second.receive_json())["status"].startswith("error:")
            await second.close()
            await disconnected(space, 1)
            assert space.waiting() == [("worker", "pending", "in")]
            await request(client, url, "out", tuple=["later"])
            assert (await first.receive_json())["tuple"] == ["later"]
            await first.close()
    run(with_server(body))


def test_internal_cancel_id_cannot_collide_with_another_pending_operation():
    async def body(url, space):
        async with aiohttp.ClientSession() as client:
            first = await client.ws_connect(url + "/v1/ws?client=worker")
            second = await client.ws_connect(url + "/v1/ws?client=worker")
            await first.send_json({"id": "p", "op": "in", "pattern": ["first"]})
            await barrier(first)
            await second.send_json({"id": "p:cancel", "op": "in", "pattern": ["second"]})
            await barrier(second)
            await first.close()
            await disconnected(space, 1)
            assert space.waiting() == [("worker", "p:cancel", "in")]
            await second.close()
            await disconnected(space)
            assert not space.waiting()
            assert not space.routes
    run(with_server(body))


def test_immediate_responses_and_id_reuse_leave_no_tracking():
    async def body(url, space):
        async with aiohttp.ClientSession() as client:
            ws = await client.ws_connect(url + "/v1/ws?client=worker")
            for _ in range(3):
                await ws.send_json({"id": "same", "op": "rdp", "pattern": ["absent"]})
                assert (await ws.receive_json())["status"] == "none"
            await ws.close()
            await disconnected(space)
            assert not space.waiting()
            assert not space.routes
    run(with_server(body))
