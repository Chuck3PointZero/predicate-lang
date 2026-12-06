# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import json
import pytest
from linda.keys import KeyTable, digest


def entry(name="alice", value=None):
    return {"name": name, "spaces": ["a"], "sha256": digest("test-key") if value is None else value}


@pytest.mark.parametrize("value", ["", "a" * 63, "a" * 65, "g" * 64, "a" * 63 + "\n", 42, [], {}, True])
def test_invalid_digest_is_rejected_without_echoing_it(value):
    with pytest.raises(ValueError, match="64-character hexadecimal string") as error:
        KeyTable([entry(value=value)])
    assert str(error.value) == "key entry 1: sha256 must be a 64-character hexadecimal string"


def test_null_and_missing_digest_are_rejected():
    for value in ({"name": "alice", "spaces": ["a"]}, {"name": "alice", "spaces": ["a"], "sha256": None}):
        with pytest.raises(ValueError, match="sha256"):
            KeyTable([value])


def test_case_normalization_accepts_one_and_rejects_duplicate():
    original = entry()
    upper = entry("bob", original["sha256"].upper())
    assert KeyTable([upper]).lookup("test-key").name == "bob"
    with pytest.raises(ValueError, match="entry 2: duplicate sha256 digest"):
        KeyTable([original, upper])


def test_load_and_atomic_replace_keep_original_authorization(tmp_path):
    table = KeyTable([entry()])
    original = table.by_digest
    duplicate = [entry(), entry("bob", digest("test-key").upper())]
    path = tmp_path / "keys.json"
    path.write_text(json.dumps({"keys": duplicate}))
    with pytest.raises(ValueError, match="duplicate"):
        KeyTable.load(path)
    with pytest.raises(ValueError, match="duplicate"):
        table.replace(duplicate)
    assert table.by_digest is original
    assert table.lookup("test-key").name == "alice"
    table.replace([entry("bob", digest("other-test-key"))])
    assert table.lookup("test-key") is None
    assert table.lookup("other-test-key").name == "bob"
