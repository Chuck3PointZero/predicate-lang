# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Ordinary multi-recipient commands obey a combined pre-mutation budget."""
import asyncio
import inspect

import pytest

from linda.limits import Limits
from linda.server import Spaces, load_space_program
from linda.wire import to_fields


async def submit(space, client, rid, op, values, **options):
    fields, args = to_fields(values)
    pairs = space.submit(client, rid, op, fields=fields, args=args,
                         send=lambda payload: None, **options)
    return await pairs if inspect.isawaitable(pairs) else pairs


@pytest.mark.parametrize("budget", ["count", "bytes"])
@pytest.mark.parametrize("recipients", ["readers", "subscribers", "mixed"])
@pytest.mark.parametrize("operation", ["out", "eval"])
def test_rejection_preserves_recipients_and_followup_delivers_all(budget, recipients, operation):
    async def body():
        limits = Limits(delivery_messages=3 if budget == "count" else 100,
                        delivery_bytes=6000 if budget == "bytes" else 1024 * 1024)
        space = Spaces(load_space_program(), limits=limits).get("test")
        count = 3 if budget == "count" else 2
        readers = count if recipients == "readers" else 1 if recipients == "mixed" else 0
        for i in range(readers):
            assert await submit(space, f"reader{i}", "wait", "rd", ["ordinary"]) == []
        for i in range(count - readers):
            pairs = await submit(space, f"subscriber{i}", "sub", "event", ["ordinary"],
                                 lease=600000, existing=False)
            assert pairs[0][1]["status"] == "ok"
        before, routes = space.records(), dict(space.routes)
        pairs = await submit(space, "writer", "rejected", operation, ["ordinary"])
        assert len(pairs) == 1 and "delivery fanout quota" in pairs[0][1]["status"]
        assert space.records() == before and space.routes == routes
        assert not space.engine.failure and not space.quotas.pending
        assert not space.tuples()
        limits.delivery_messages = 100
        limits.delivery_bytes = 1024 * 1024
        pairs = await submit(space, "writer", "accepted", operation, ["ordinary"])
        replies = [payload for _callback, payload in pairs]
        assert len(replies) == readers + 1
        assert {p["status"] for p in replies} == {"ok"}
        assert not space.waiting() and not space.routes
        for i in range(count - readers):
            notes = space.mailbox(f"subscriber{i}").take()
            assert len(notes) == 1 and notes[0]["tuple"] == ["ordinary"]
        assert not space.engine.failure
    asyncio.run(body())


def test_existing_notifications_include_initiating_reply():
    async def body():
        space = Spaces(load_space_program(), limits=Limits(delivery_messages=1)).get("test")
        assert (await submit(space, "writer", "one", "out", ["ordinary"]))[0][1]["status"] == "ok"
        pairs = await submit(space, "observer", "sub", "event", ["ordinary"], lease=600000)
        assert "fanout" in pairs[0][1]["status"]
        assert not space.subscriptions() and space.tuples() == [["ordinary"]]
        assert (await submit(space, "observer", "sub", "event", ["ordinary"],
                             lease=600000, existing=False))[0][1]["status"] == "ok"
    asyncio.run(body())


def test_initiating_ownership_error_is_included_in_byte_estimate():
    async def body():
        space = Spaces(load_space_program(), limits=Limits(delivery_bytes=3000)).get('test')
        head = 'ordinary-type-' * 150
        assert (await submit(space, 'owner', 'claim', 'claim', [head]))[0][1]['status'] == 'ok'
        reply = (await submit(space, 'other', 'write', 'out', [head]))[0][1]
        assert 'delivery fanout quota' in reply['status']
        assert not space.tuples() and not space.engine.failure
        assert len(space.records()['Writer']) == 1
    asyncio.run(body())
