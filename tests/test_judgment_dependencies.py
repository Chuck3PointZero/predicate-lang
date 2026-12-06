# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from test_diagnostics import compile_src

BASE = '''module m
template Input: event, input { id: str }
template Flag: state { id: str }
template Next: state { id: str }
template Support: state, input { id: str }
rule model_fact
when
 Input(id: x)
 Judgment(about: x, status: "answered")
then
 assert Flag(id: x)
end
'''


def assert_gate(source, extra=None):
    ds=compile_src(source,extra=extra)
    errors=[d for d in ds if d.severity == "error"]
    assert any(d.code == "P0410" for d in errors), ds
    return errors


@pytest.mark.parametrize("condition", ["Flag(id: x)", "not Flag(id: x)", "exists Flag(id: x)",
    "any { Flag(id: x) } or { Next(id: x) }", "forall Flag(id: x) => Next(id: x)"])
def test_derived_model_facts_cannot_drive_hard_denial(condition):
    errors=assert_gate(BASE+f'''
rule deny
when
 e = Input(id: x)
 {condition}
then
 assert Deny(event: e, rule: "R", why: "model-derived")
end
''')
    assert any("Flag" in d.message or any("Flag" in n for n in d.notes) for d in errors)


def test_multi_hop_and_conditional_action():
    assert_gate(BASE+'''
rule next
when
 Flag(id: x)
then
 if x != "" { assert Next(id: x) }
end
rule deny
when
 e = Input(id: x)
 Next(id: x)
then
 assert Deny(event: e, rule: "R", why: "two hops")
end
''')


def test_cross_module_dependency():
    assert_gate(BASE,extra={"other.pred":'''module other
use m.*
rule deny
when
 e = Input(id: x)
 Flag(id: x)
then
 assert Deny(event: e, rule: "R", why: "cross module")
end
'''})


@pytest.mark.parametrize("action", ['retract s', 'modify s(id: "changed")'])
def test_model_influence_cannot_remove_support_for_decisions(action):
    assert_gate(BASE+f'''
rule warning
when
 e = Input(id: x)
 Support(id: x)
then
 assert Warn(event: e, rule: "W", why: "deterministic")
end
rule erase
when
 Flag(id: x)
 s = Support(id: x)
then
 {action}
end
''')


@pytest.mark.parametrize("action", ['retract d', 'modify d(why: "changed")'])
def test_indirect_decision_mutations_are_rejected(action):
    assert_gate(BASE+f'''
rule erase
when
 Flag(id: x)
 d = Deny(rule: "R")
then
 {action}
end
''')


def test_judgment_mutation_of_guard_state_is_tracked():
    assert_gate(BASE+'''
rule change
when
 Flag(id: x)
 s = Support(id: x)
then
 modify s(id: "changed")
end
rule deny
when
 e = Input(id: x)
 Support(id: x)
then
 assert Deny(event: e, rule: "R", why: "changed state")
end
''')


def test_advice_escalation_and_independent_deterministic_denials_are_valid():
    ds=compile_src(BASE+'''
rule advise
when
 Flag(id: x)
then
 assert Advice(about: x, rule: "A", why: "model advice") keep
end
rule escalate
when
 e = Input(id: x)
 Flag(id: x)
then
 assert Escalate(event: e, to: "human", why: "uncertain")
end
rule deterministic
when
 e = Input(id: x)
 Support(id: x)
then
 assert Deny(event: e, rule: "D", why: "deterministic")
end
''')
    assert not [d for d in ds if d.severity == "error"], ds


@pytest.mark.parametrize("form", ["judged looks_bad(about: x) == yes", "abstained looks_bad(about: x)"])
def test_declared_judgment_forms_propagate_influence(form):
    declaration = '''judgment looks_bad: yesno {
 question "Bad?"
 state { id: str }
 abstain ignore
 may_block false
}
'''
    source=BASE.replace("rule model_fact",declaration+"rule model_fact").replace('Judgment(about: x, status: "answered")',form)
    assert_gate(source+'''
rule deny
when
 e = Input(id: x)
 Flag(id: x)
then
 assert Deny(event: e, rule: "R", why: "indirect")
end
''')


def test_typed_reference_reads_observe_mutated_support():
    assert_gate(BASE+'''
template Holder: state, input { node: ref[Support] }
rule change
when
 Flag(id: x)
 s = Support(id: x)
then
 modify s(id: "changed")
end
rule deny
when
 e = Input(id: x)
 Holder(node: s)
 check s.id == x
then
 assert Deny(event: e, rule: "R", why: "reference dependency")
end
''')


def test_unknown_templates_remain_normal_diagnostics():
    ds=compile_src("module m\nrule r\nwhen\n Missing()\nthen\n halt \"x\"\nend\n")
    assert any(d.code == "P0213" for d in ds)
