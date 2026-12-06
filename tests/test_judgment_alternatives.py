# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Alternative branches must not hide advisory mutations from either gate."""
import pytest

from test_diagnostics import compile_src


DECLARATIONS = '''module m
template Input: event, input { id: str }
template Scratch: state { id: str; why: str }
template Support: state, input { id: str }
template Flag: state { id: str }
judgment advisory: yesno {
 question "Review?"
 state { id: str }
 abstain ignore
 may_block false
}
rule derive
when
 Input(id: x)
 judged advisory(about: x) == yes
then
 assert Flag(id: x)
end
rule deny
when
 e = Input(id: x)
 Support(id: x)
then
 assert Deny(event: e, rule: "D", why: "deterministic")
end
'''


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("indirect", [False, True])
@pytest.mark.parametrize("target,action", [
    ('Deny(rule: "D")', 'retract d'),
    ('Deny(rule: "D")', 'modify d(why: "changed")'),
    ('Support(id: x)', 'retract d'),
    ('Support(id: x)', 'modify d(id: "changed")'),
])
def test_advisory_alternative_mutations_rejected(reverse, nested, indirect, target, action):
    branches = [f'd = {target}', 'd = Scratch()']
    if reverse:
        branches.reverse()
    if nested:
        branches[0] = f'any {{ {branches[0]} }} or {{ d = Scratch() }}'
    alternative = f'any {{ {branches[0]} }} or {{ {branches[1]} }}'
    condition = 'Flag(id: x)' if indirect else 'judged advisory(about: x) == yes'
    rule = f'''rule erase
when
 Input(id: x)
 {condition}
 {alternative}
then
 {action}
end
'''
    # Cross-module rules use the same conservative influence graph.
    ds = compile_src(DECLARATIONS, extra={"other.pred": "module other\nuse m.*\n" + rule})
    errors = [d for d in ds if d.severity == "error"]
    assert any(d.code == "P0410" for d in errors), errors
    assert not [d for d in errors if d.code != "P0410"], errors


@pytest.mark.parametrize("alternative", [
    'any { d = Scratch(id: "one") } or { d = Scratch(id: "two") }',
    'any { any { d = Scratch(id: "one") } or { d = Scratch(id: "two") } } or { d = Scratch(id: "three") }',
])
def test_safe_advisory_alternatives_remain_usable(alternative):
    ds = compile_src(DECLARATIONS + '''
rule clear_scratch
when
 Input(id: x)
 judged advisory(about: x) == yes
 ALTERNATIVE
then
 retract d
 assert Advice(about: x, rule: "A", why: "advisory") keep
end
'''.replace("ALTERNATIVE", alternative))
    assert not [d for d in ds if d.severity == "error"], ds
