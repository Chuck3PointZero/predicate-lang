# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest

from predicate.runtime.engine import Engine, PredRuntimeError
from predicate.runtime.values import FactRef, FactView
from test_reference_isolation import program


@pytest.mark.parametrize("operation", ["modify", "retract"])
@pytest.mark.parametrize("reference", [False, True])
@pytest.mark.parametrize("template", ["Node", "Other"])
def test_foreign_fact_id_never_selects_a_local_mutation_target(tmp_path, operation, reference, template):
    p = program(tmp_path)
    a, b = Engine(p), Engine(p)
    foreign = a.assert_input("Node", {"value": 111})
    local = b.assert_input(template, {"value": 222})
    assert foreign.fact_id == local.fact_id
    if reference:
        foreign = FactRef(foreign.fact_id, a)
    before = (dict(b._keys), dict(b._noloop), list(b.step_outputs))
    with pytest.raises(PredRuntimeError, match="owned by this engine"):
        if operation == "modify":
            b._modify(foreign, {"value": 333})
        else:
            b.retract(foreign)
    assert a.facts("Node")[0].value == 111
    assert b.facts(template)[0].value == 222
    assert (b._keys, b._noloop, b.step_outputs) == before


@pytest.mark.parametrize("operation", ["modify", "retract"])
def test_unowned_and_wrong_template_handles_are_rejected(tmp_path, operation):
    e = Engine(program(tmp_path))
    node = e.assert_input("Node", {"value": 1})
    unowned = FactView(node._fact)
    wrong = FactView(node._fact, e)
    wrong.template = "Other"
    for bad in (unowned, wrong, object()):
        with pytest.raises(PredRuntimeError):
            if operation == "modify":
                e._modify(bad, {"value": 9})
            else:
                e.retract(bad)
        assert e.facts("Node")[0].value == 1


def test_same_engine_references_and_retracted_handles_keep_their_contract(tmp_path):
    e = Engine(program(tmp_path))
    node = e.assert_input("Node", {"value": 1})
    ref = FactRef(node.fact_id, e)
    e._modify(ref, {"value": 2})
    assert e.facts("Node")[0].value == 2
    e.retract(ref)
    e.retract(node)  # already gone: harmless
    e._modify(node, {"value": 3})
    assert not e.facts("Node")
    assert any("retracted fact" in n for n in e.notices)


def test_rule_actions_use_the_same_mutation_target_validation(tmp_path, monkeypatch):
    e = Engine(program(tmp_path, '''
rule change
when
 n = Node(value: 1)
then
 modify n(value: 2)
end
rule remove
when
 n = Node(value: 2)
then
 retract n
end
'''))
    calls = []
    original = e._mutation_target
    def checked(view):
        calls.append(view.fact_id)
        return original(view)
    monkeypatch.setattr(e, "_mutation_target", checked)
    e.assert_input("Node", {"value": 1})
    e.run()
    assert len(calls) == 2
    assert not e.facts("Node")
