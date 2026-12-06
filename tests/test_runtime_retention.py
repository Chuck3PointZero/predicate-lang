# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine
from linda.server import Space


def program(tmp_path):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text('''module m
template Trigger: event, input { n: int }
template Derived: state { n: int }
template Held: state, input { n: int; xs: list[int]; key(n) }
rule derive
when
 Trigger(n: n)
then
 assert Derived(n: n)
end
''')
    path, _, p = build(str(tmp_path))
    return load_program(path, p.root)


def test_repeated_short_hooks_release_dead_handles(tmp_path, monkeypatch):
    monkeypatch.setattr(Engine, "CLEANUP_INTERVAL", 32, raising=False)
    p = program(tmp_path)
    e, other = Engine(p), Engine(p)
    held=e.assert_input("Held", {"n":1,"xs":[1,2]})
    other.assert_input("Held", {"n":2,"xs":[3,4]})
    for i in range(1000): e.hook("step", [("Trigger", {"n": i})])
    assert len(e._facts) <= 34
    assert [f.template for f in e.facts()] == ["Held"]
    assert e.view(held.fact_id).xs == (1,2)
    assert other.facts("Held")[0].xs == (3,4)
    assert len(e._keys) == 1


@pytest.mark.parametrize("limit", [0, 5, None])
def test_trace_retention_is_explicit_without_losing_step_results(tmp_path, limit):
    e=Engine(program(tmp_path), trace_limit=limit)
    for i in range(20):
        result=e.hook("step", [("Trigger", {"n":i})])
        assert result.run.fired == ["m.derive"]
    assert len(e.trace) == (20 if limit is None else limit)
    assert all(ref == "m.derive" for ref in e.trace)


def test_short_direct_runs_share_cleanup_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(Engine, "CLEANUP_INTERVAL", 16, raising=False)
    e=Engine(program(tmp_path))
    for i in range(100):
        f=e.assert_input("Trigger", {"n":i})
        e.run()
        e.retract(f)
    assert len(e._facts) <= 17


def test_linda_disables_retained_trace_by_default():
    from linda.server import load_space_program
    space=Space(load_space_program())
    for i in range(20): space.submit("a",str(i),"out",fields=(("str","x"),("int",str(i))))
    assert space.engine.trace == []


def test_negative_trace_limit_is_rejected(tmp_path):
    with pytest.raises(ValueError): Engine(program(tmp_path), trace_limit=-1)
