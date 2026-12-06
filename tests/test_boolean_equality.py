# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine


@pytest.mark.parametrize("n", [-2, 0, 5, 10, 12])
@pytest.mark.parametrize("op", ["==", "!="])
def test_computed_boolean_equality(tmp_path, n, op):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text(f'''module m
template Input: state, input {{ n: int }}
template Out: state, output {{ kind: str }}
fn same(a: bool, b: bool) -> bool = a {op} b
rule native
when
 Input(n: n)
 check (n > 0) {op} (n < 10)
then
 assert Out(kind: "native")
end
rule fallback
when
 Input(n: n)
 check same(n > 0, n < 10)
then
 assert Out(kind: "fallback")
end
''')
    path, _, project = build(str(tmp_path))
    engine = Engine(load_program(path, project.root))
    engine.assert_input("Input", {"n": n})
    engine.run()
    expected = (n > 0) == (n < 10)
    if op == "!=": expected = not expected
    assert sorted(f.kind for f in engine.facts("Out")) == (["fallback", "native"] if expected else [])
