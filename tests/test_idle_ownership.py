# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

from linda.server import Spaces, load_space_program
from linda.wire import to_fields


def test_idle_pruning_preserves_writer_claim(monkeypatch):
    monkeypatch.setattr("linda.server.time.monotonic", lambda: 1000)
    spaces = Spaces(load_space_program(), idle_ttl=300)
    space = spaces.get("claimed")
    replies = []
    def submit(client, rid, op, values):
        fields, args = to_fields(values)
        for send, payload in space.submit(client, rid, op, fields=fields, args=args, send=replies.append):
            send(payload)
        return replies[-1]
    assert submit("alice", "claim", "claim", ["reserved"])["status"] == "ok"
    assert "belongs to alice" in submit("bob", "before", "out", ["reserved", 1])["status"]
    space.last_used = 0
    empty = spaces.get("empty")
    empty.last_used = 0
    spaces.prune()
    assert spaces.by_name.get("claimed") is space
    assert "empty" not in spaces.by_name
    assert "belongs to alice" in submit("bob", "after", "out", ["reserved", 2])["status"]
