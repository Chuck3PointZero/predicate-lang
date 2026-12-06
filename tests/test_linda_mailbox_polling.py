# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Mailbox ownership across ordinary REST poll and maintenance lifecycles."""
import asyncio

import aiohttp
import pytest

from linda.server import Mailbox, start
from test_linda import run


def test_poll_before_subscription_survives_pruning():
    async def body():
        runner, url, spaces = await start()
        try:
            async with aiohttp.ClientSession() as session:
                async def post(op, **body):
                    async with session.post(url + "/v1/" + op, json=body) as response:
                        assert response.status == 200
                        return await response.json()
                pending = asyncio.create_task(post("events", client="observer", timeout=5))
                async with asyncio.timeout(5):
                    while not spaces.by_name or not spaces.get("default").mailboxes.get("observer"):
                        await asyncio.sleep(0)
                    space = spaces.get("default")
                    box = space.mailboxes["observer"]
                    while box.waiters != 1:
                        await asyncio.sleep(0)
                space.prune()
                assert space.mailboxes["observer"] is box
                assert not space.idle()
                sub = await post("event", client="observer", pattern=["topic"], lease=60000)
                assert sub["status"] == "ok"
                await post("out", tuple=["topic"])
                result = await asyncio.wait_for(pending, 2)
                assert result["events"][0]["event"] == sub["tuple"][0]
                assert result["events"][0]["tuple"] == ["topic"]
                assert box.waiters == 0
                await post("unevent", client="observer", target=sub["tuple"][0])
                box.take()
                space.prune()
                assert "observer" not in space.mailboxes
                assert not space.connections
        finally:
            await runner.cleanup()
    run(body())


@pytest.mark.parametrize("outcome", ["timeout", "cancel", "error"])
def test_poll_releases_reference_on_every_exit(outcome, monkeypatch):
    async def body():
        box = Mailbox()
        if outcome == "error":
            async def fail():
                raise RuntimeError("wait failed")
            monkeypatch.setattr(box.ready, "wait", fail)
            with pytest.raises(RuntimeError, match="wait failed"):
                await box.poll(1)
        elif outcome == "timeout":
            assert await box.poll(0.001) == []
        else:
            task = asyncio.create_task(box.poll(30))
            async with asyncio.timeout(1):
                while box.waiters != 1:
                    await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert box.waiters == 0
        box.append({"event": "sub", "kind": "match"})
        assert len(await box.poll(1)) == 1
        assert box.waiters == 0
    run(body())


def test_concurrent_polls_share_batch_without_duplicate_delivery():
    async def body():
        box = Mailbox()
        polls = [asyncio.create_task(box.poll(5)) for _ in range(2)]
        async with asyncio.timeout(1):
            while box.waiters != 2:
                await asyncio.sleep(0)
        note = {"event": "subscription", "kind": "match"}
        box.append(note)
        results = await asyncio.wait_for(asyncio.gather(*polls), 1)
        assert sorted(map(len, results)) == [0, 1]
        assert [item for batch in results for item in batch] == [note]
        assert box.waiters == 0
    run(body())
