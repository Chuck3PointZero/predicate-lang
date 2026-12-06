# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Declared containers read consistently regardless of shared interning order."""
import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine
from predicate.runtime.values import FactRef, INTERN, PMap, normalize


def program(tmp_path):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text('''module m
template Ints: state, input { xs: list[int]; nested: map[int, tuple[list[int], float, bool]] }
template Floats: state, input { xs: list[float]; nested: map[float, tuple[list[float], int, bool]] }
template Link: state, input { target: ref[Ints] }
template Out: state, output { path: str; value: int; nested: int }
rule direct
when
 Ints(xs: xs, nested: n)
then
 assert Out(path: "direct", value: xs[xs[0]], nested: n[xs[0]].0[xs[0]])
end
rule whole
when
 f = Ints()
then
 assert Out(path: "whole", value: f.xs[f.xs[0]], nested: f.nested[f.xs[0]].0[f.xs[0]])
end
rule referenced
when
 Link(target: f)
then
 assert Out(path: "reference", value: f.xs[f.xs[0]], nested: f.nested[f.xs[0]].0[f.xs[0]])
end
''')
    path, _, p = build(str(tmp_path))
    return load_program(path, p.root)


@pytest.mark.parametrize("float_first", [True, False])
@pytest.mark.parametrize("other_engine", [True, False])
def test_all_reads_share_declared_nested_types(tmp_path, float_first, other_engine):
    # Sweep only unreferenced values: live facts from other engines stay valid.
    INTERN.sweep()
    prog = program(tmp_path)
    e = Engine(prog)
    other = Engine(prog) if other_engine else e
    # Unique tails avoid symbols retained by another parameter's live engine.
    n = 7610 + int(float_first) + 2 * int(other_engine)
    ints = {"xs": [1, n], "nested": {1: ([1, n], n, True)}}
    floats = {"xs": [1.0, float(n)], "nested": {1.0: ([1.0, float(n)], n, True)}}
    if float_first:
        f = other.assert_input("Floats", floats)
    i = e.assert_input("Ints", ints)
    if not float_first:
        f = other.assert_input("Floats", floats)
    assert i._fact["xs"] == f._fact["xs"]
    assert i._fact["nested"] == f._fact["nested"]
    e.assert_input("Link", {"target": i})
    for view in (i, e.view(i.fact_id), FactRef(i.fact_id, e), e.facts("Link")[0].target):
        for _ in range(2):
            assert all(type(x) is int for x in view.xs)
            assert type(next(iter(view.nested))) is int
            assert all(type(x) is int for x in view.nested[1][0])
            assert type(view.nested[1][1]) is float
            assert view.nested[1][2] is True
    assert all(type(x) is float for x in f.xs)
    assert type(next(iter(f.nested))) is float
    assert all(type(x) is float for x in f.nested[1][0])
    assert type(f.nested[1][1]) is int
    result = e.run()
    assert result.quiescent
    assert {(o.path, o.value, o.nested) for o in e.facts("Out")} == {
        (path, n, n) for path in ("direct", "whole", "reference")}
    assert not e.notices and not e.errors


def test_normalization_preserves_optional_and_boolean_values():
    assert normalize(None, ("l", "i")) is None
    assert normalize((True, None, 1.25), ("l", "i")) == (True, None, 1.25)
    result = normalize({True: (None, False, 2)}, ("m", "i", ("t", "i", "f", "f")))
    assert isinstance(result, PMap)
    assert next(iter(result)) is True
    assert result[True] == (None, False, 2.0)
    assert result[True][1] is False
    assert type(result[True][2]) is float
