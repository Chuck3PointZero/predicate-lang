# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine, PredRuntimeError


def make_engine(tmp_path, annotation="@no_loop"):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text(f'''module m
template Counter: state, input {{ id: int; value: int }}
rule inc {annotation}
when
 c = Counter(value: n)
then
 modify c(value: n + 1)
end
''')
    path, _, p = build(str(tmp_path))
    return Engine(load_program(path, p.root))


def test_no_loop_runs_once_and_allows_later_host_changes(tmp_path):
    e = make_engine(tmp_path)
    for i in range(2): e.assert_input("Counter", {"id": i, "value": 0})
    assert len(e.run(10).fired) == 2
    assert [f.value for f in e.facts("Counter")] == [1,1]
    e._modify(e.facts("Counter")[0], {"value": 10})
    assert len(e.run(10).fired) == 1
    assert sorted(f.value for f in e.facts("Counter")) == [1,11]


def test_regular_rule_still_repeats(tmp_path):
    e = make_engine(tmp_path, "")
    e.assert_input("Counter", {"id": 1, "value": 0})
    assert e.run(3).budget_hit
    assert e.facts("Counter")[0].value == 3


def test_failed_modify_does_not_leave_origin(tmp_path):
    e = make_engine(tmp_path)
    f = e.assert_input("Counter", {"id": 1, "value": 0})
    with pytest.raises(PredRuntimeError): e._modify(f, {"value": "bad"})
    assert f.fact_id not in e._noloop
    assert len(e.run(10).fired) == 1


def test_other_rule_modification_can_activate_no_loop_rule(tmp_path):
    e = make_engine(tmp_path)
    # Rebuild the project with another rule that owns a later modification.
    source = tmp_path / "m.pred"
    source.write_text(source.read_text() + '''
rule reset
 salience guard
when
 c = Counter(value: 1)
then
 modify c(value: 10)
end
''')
    path, _, p = build(str(tmp_path))
    e = Engine(load_program(path, p.root))
    e.assert_input("Counter", {"id": 1, "value": 0})
    result = e.run(10)
    assert result.fired == ["m.inc", "m.reset", "m.inc"]
    assert e.facts("Counter")[0].value == 11
