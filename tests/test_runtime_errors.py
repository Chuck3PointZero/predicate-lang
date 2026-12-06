# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine, PredRuntimeError


def engine(tmp_path, check="broken(n)", action='assert Deny(event: e, rule: "R", why: "unsafe")', broken='raise ValueError("broken guard")', unknown=False):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "ext.py").write_text("def broken(n):\n    " + broken + "\n")
    (tmp_path / "m.pred").write_text(f'''module m
extern python "ext" {{ pred broken(n: int) }}
template Input: event, input {{ n: int }}
rule guard
when
 e = Input(n: n)
 {"Self(agent: x)" if unknown else ""}
 check {check}
then
 {action}
end
''')
    path, _, p = build(str(tmp_path))
    result = Engine(load_program(path, p.root))
    if unknown:
        result.assert_fact("Self", {"agent": None})
    return result


@pytest.mark.parametrize("error", ["ValueError", "TypeError", "AttributeError", "KeyError"])
def test_guard_failure_never_returns_allow(tmp_path, error):
    e = engine(tmp_path, broken=f'raise {error}("broken guard")')
    with pytest.raises(PredRuntimeError, match="broken guard"):
        e.hook("test", [("Input", {"n": 1})])


def test_no_activation_run_reports_matching_failure(tmp_path):
    e = engine(tmp_path)
    # A callback may have failed before run(), including native host assertions.
    e.assert_fact("Input", {"n": 1})
    with pytest.raises(PredRuntimeError, match="broken guard"):
        e.run()


def test_error_in_rhs_is_reported(tmp_path):
    e = engine(tmp_path, check="n > 0", action='assert Deny(event: e, rule: "R", why: str(broken(n)))')
    with pytest.raises(PredRuntimeError, match="broken guard"):
        e.hook("test", [("Input", {"n": 1})])


def test_valid_guard_still_denies(tmp_path):
    e = engine(tmp_path, broken="return n > 0")
    assert e.hook("test", [("Input", {"n": 1})]).verdict == "block"


@pytest.mark.parametrize("check", ['len(none) > 0', '[1][5] > 0', 'none + 1 > 0',
    'none < 1', '1 in none', 'capture(re"(a)", "b", 1) == "a"'])
def test_documented_undefined_expressions_are_not_runtime_faults(tmp_path, check):
    e = engine(tmp_path, check=check.replace("none", "x"), broken="return True", unknown=True)
    assert e.hook("test", [("Input", {"n": 1})]).verdict == "allow"
    assert e.notices
    assert not e.errors


def test_undefined_length_in_rhs_skips_actions_without_a_runtime_fault(tmp_path):
    e = engine(tmp_path, check="n > 0", unknown=True,
               action='assert Deny(event: e, rule: "R", why: str(len(x)))')
    assert e.hook("test", [("Input", {"n": 1})]).verdict == "allow"
    assert e.notices
    assert not e.errors


@pytest.mark.parametrize("value", ['"ab"', '[1, 2]', '{"a": 1, "b": 2}'])
def test_defined_length_still_participates_in_guard_decisions(tmp_path, value):
    e = engine(tmp_path, check=f"len({value}) == 2")
    assert e.hook("test", [("Input", {"n": 1})]).verdict == "block"
    assert not e.errors
    assert not e.notices


def test_modify_matching_error_is_reported(tmp_path):
    e = engine(tmp_path, broken='return True if n == 0 else (_ for _ in ()).throw(ValueError("modified guard"))')
    e.assert_input("Input", {"n": 0})
    e._modify(e.facts("Input")[0], {"n": 1})
    with pytest.raises(PredRuntimeError, match="modified guard"):
        e.run()


def test_judgment_backend_failure_is_reported(tmp_path):
    e = engine(tmp_path, broken="return True")
    e.assert_fact("JudgmentRequest", {"q": "unknown", "about": "x", "state": {}})
    # Include a real declared backend target to exercise backend exception handling.
    from predicate.runtime.engine import Judgment
    e.p.judgments["unknown"] = Judgment("unknown", "yesno", [], "q", "ignore", None, None)
    def fail(*args): raise ValueError("backend failed")
    e.judge_backend = fail
    with pytest.raises(PredRuntimeError, match="backend failed"):
        e.run()
