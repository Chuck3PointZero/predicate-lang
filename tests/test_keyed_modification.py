# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine, PredRuntimeError
from predicate.runtime import engine as runtime


def make_engine(tmp_path, rules=""):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text('''module m
template Node: state, input { id: str; part: int = 0; value: int; key(id, part) }
''' + rules)
    path, _, project = build(str(tmp_path))
    return Engine(load_program(path, project.root))


def assert_original_key(e):
    assert [(f.id, f.part, f.value) for f in e.facts("Node")] == [("a", 0, 1)]
    with pytest.raises(PredRuntimeError, match="key conflict"):
        e.assert_input("Node", {"id": "a", "value": 9})
    e.assert_input("Node", {"id": "b", "value": 2})


@pytest.mark.parametrize("changes", [{"id": "b", "value": "invalid"},
    {"id": "b", "value": 2**100}, {"id": "b", "missing": 1}])
def test_rejected_changes_preserve_live_uniqueness(tmp_path, changes):
    e = make_engine(tmp_path)
    node = e.assert_input("Node", {"id": "a", "value": 1})
    with pytest.raises((PredRuntimeError, OverflowError)):
        e._modify(node, changes)
    assert_original_key(e)
    assert not e._modifying


def test_encoding_failure_preserves_original_key(tmp_path, monkeypatch):
    e = make_engine(tmp_path)
    node = e.assert_input("Node", {"id": "a", "value": 1})
    original = runtime.encode
    def encode(value, engine):
        if value == "b":
            raise ValueError("injected encoding failure")
        return original(value, engine)
    with monkeypatch.context() as patch:
        patch.setattr(runtime, "encode", encode)
        with pytest.raises(ValueError, match="encoding failure"):
            e._modify(node, {"id": "b"})
    assert_original_key(e)


def test_native_failure_preserves_key_and_no_loop_metadata(tmp_path, monkeypatch):
    e = make_engine(tmp_path)
    node = e.assert_input("Node", {"id": "a", "value": 1})
    e._noloop[node.fact_id] = 7
    def fail(*args, **kwargs):
        raise RuntimeError("native modification failure")
    with monkeypatch.context() as patch:
        patch.setattr(type(node._fact), "modify_slots", fail)
        with pytest.raises(RuntimeError, match="native modification failure"):
            e._modify(node, {"id": "b"}, origin=8)
    assert e._noloop[node.fact_id] == 7
    assert_original_key(e)


def test_successive_changes_use_the_live_composite_key(tmp_path):
    e = make_engine(tmp_path)
    node = e.assert_input("Node", {"id": "a", "value": 1})
    e._modify(node, {"id": "b"})
    e._modify(node, {"id": "c", "part": 1})
    e._modify(node, {"value": 3})
    assert [(f.id, f.part, f.value) for f in e.facts("Node")] == [("c", 1, 3)]
    e.assert_input("Node", {"id": "a", "value": 4})
    e.assert_input("Node", {"id": "b", "value": 5})
    e.assert_input("Node", {"id": "c", "part": 0, "value": 6})
    with pytest.raises(PredRuntimeError, match="key conflict"):
        e.assert_input("Node", {"id": "c", "part": 1, "value": 7})


def test_conflicting_modification_does_not_change_either_fact(tmp_path):
    e = make_engine(tmp_path)
    a = e.assert_input("Node", {"id": "a", "value": 1})
    e.assert_input("Node", {"id": "b", "value": 2})
    with pytest.raises(PredRuntimeError, match="key conflict"):
        e._modify(a, {"id": "b", "value": 3})
    assert [(f.id, f.value) for f in e.facts("Node")] == [("a", 1), ("b", 2)]


def test_callbacks_cannot_reenter_mutation_during_native_key_transition(tmp_path, monkeypatch):
    e = make_engine(tmp_path)
    node = e.assert_input("Node", {"id": "a", "value": 1})
    original = type(node._fact).modify_slots
    def rematch(fact, **slots):
        original(fact, **slots)
        for action in (lambda: e.assert_input("Node", {"id": "a", "value": 2}),
                       lambda: e._modify(node, {"id": "c"}), lambda: e.retract(node)):
            with pytest.raises(PredRuntimeError, match="rematching"):
                action()
    with monkeypatch.context() as patch:
        patch.setattr(type(node._fact), "modify_slots", rematch)
        e._modify(node, {"id": "b"})
    assert e.facts("Node")[0].id == "b"
    e.assert_input("Node", {"id": "a", "value": 2})


def test_rule_driven_key_changes_preserve_logical_support_and_outputs(tmp_path):
    e = make_engine(tmp_path, '''
template Output: state, output { id: str }
rule rename @no_loop
when
 n = Node(id: "a")
then
 modify n(id: "b")
end
rule observe
when
 Node(id: id)
then
 assert Output(id: id)
end
''')
    e.assert_input("Node", {"id": "a", "value": 1})
    e.run()
    assert e.facts("Node")[0].id == "b"
    assert [f.id for f in e.facts("Output")] == ["b"]
    e.assert_input("Node", {"id": "a", "value": 2})
