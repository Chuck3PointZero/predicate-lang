# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The static key table: which API key may use which spaces.

The file holds only SHA-256 digests of the keys, never the keys themselves:

    {"keys": [{"name": "alice", "sha256": "<hex digest>", "spaces": ["alpha", "shared"]},
              {"name": "bob",   "sha256": "<hex digest>", "spaces": ["shared"]}]}

`name` identifies the key holder. It must be unique, because the server scopes client
names by it: alice's client "obs" is "alice:obs", so in a shared space nobody can
renew, end or cancel what another key holder started.

Make a key (prints it once; the table only gets its digest):

    python -m linda keys new --file keys.json --name alice --space alpha --space shared
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass

from .identifiers import HOLDER_NAME_MAX

from .audit import SecurityAudit

SPACE_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
HOLDER_NAME = re.compile(rf"[A-Za-z0-9_.-]{{1,{HOLDER_NAME_MAX}}}")


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@dataclass(frozen=True)
class Grant:
    name: str
    spaces: frozenset


class KeyTable:
    def __init__(self, entries, *, audit=None):
        self.audit = audit or SecurityAudit()
        self.by_digest: dict[str, Grant] = {}
        names = set()
        for index, e in enumerate(entries, 1):
            raw_digest = e.get("sha256")
            if not isinstance(raw_digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", raw_digest):
                raise ValueError(f"key entry {index}: sha256 must be a 64-character hexadecimal string")
            normalized = raw_digest.lower()
            if normalized in self.by_digest:
                raise ValueError(f"key entry {index}: duplicate sha256 digest")
            name, spaces = e["name"], e["spaces"]
            if not HOLDER_NAME.fullmatch(name) or name in names:
                raise ValueError(f"key holder names must be unique and plain: {name!r}")
            bad = [s for s in spaces if not SPACE_NAME.fullmatch(s)]
            if bad:
                raise ValueError(f"bad space name(s) for {name}: {bad}")
            names.add(name)
            self.by_digest[normalized] = Grant(name, frozenset(spaces))

    @classmethod
    def load(cls, path):
        with open(path) as f:
            return cls(json.load(f)["keys"])

    def lookup(self, key: str) -> Grant | None:
        return self.by_digest.get(digest(key)) if key else None

    def replace(self, entries, *, actor="administrator", correlation=None):
        """Administrative live replacement; validate completely before swapping."""
        try:
            replacement = KeyTable(entries).by_digest
        except Exception:
            self.audit.emit("grants_replaced", reason="invalid_grants", outcome="failure",
                            actor=actor, subject="key_table", correlation=correlation)
            raise
        self.by_digest = replacement
        self.audit.emit("grants_replaced", reason="replaced", outcome="success",
                        actor=actor, subject="key_table", correlation=correlation)

    def revoke(self, name, *, actor="administrator", correlation=None):
        """Revoke a holder, invalidating new requests, tickets, and live sockets."""
        previous = len(self.by_digest)
        self.by_digest = {key: grant for key, grant in self.by_digest.items() if grant.name != name}
        removed = len(self.by_digest) < previous
        self.audit.emit("grant_revoked", reason="revoked" if removed else "not_found",
                        outcome="success" if removed else "denied", actor=actor,
                        subject=name, correlation=correlation)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m linda keys", description="Manage the Linda server's key table")
    sub = ap.add_subparsers(dest="cmd", required=True)
    new = sub.add_parser("new", help="make a key and add its digest to the table")
    new.add_argument("--file", required=True)
    new.add_argument("--name", required=True)
    new.add_argument("--space", action="append", required=True)
    a = ap.parse_args(argv)
    table = {"keys": []}
    if os.path.exists(a.file):
        with open(a.file) as f:
            table = json.load(f)
    key = secrets.token_urlsafe(32)
    table["keys"].append({"name": a.name, "sha256": digest(key), "spaces": a.space})
    KeyTable(table["keys"])                         # validate before writing
    with open(a.file, "w") as f:
        json.dump(table, f, indent=2)
    print(key)


if __name__ == "__main__":
    main()
