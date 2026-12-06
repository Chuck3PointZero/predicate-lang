# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""An ordering test in a pattern on an optional slot holding none is undefined (spec §6.6): the
match is discarded, the engine does not raise. With a value, the comparison works as usual."""
import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

OPS = {"lt": "<", "le": "<=", "gt": ">", "ge": ">="}


@pytest.fixture(scope="module")
def prog(tmp_path_factory):
    root = tmp_path_factory.mktemp("optional_cmp")
    rules = []
    for name, op in OPS.items():
        rules.append(f"""
rule var_{name}
when
  H(id: i, k: k, d: {op} k)
then
  assert Out(id: i, rule: "var_{name}")
end

rule const_{name}
when
  H(id: i, d: {op} 2)
then
  assert Out(id: i, rule: "const_{name}")
end

rule float_{name}
when
  H(id: i, f: {op} 1.5)
then
  assert Out(id: i, rule: "float_{name}")
end
""")
    (root / "predicate.toml").write_text('[engine]\nfocus = ["m"]\n')
    (root / "m.pred").write_text("""module m
template H: state, input {
  id: str
  k:  int
  d:  int?
  f:  float?
}
template Out: state, output {
  id:   str
  rule: str
}
""" + "".join(rules))
    path, _diags, proj = build(str(root))
    return load_program(path, proj.root)


def fired(prog, **slots):
    e = Engine(prog)
    e.assert_input("H", {"id": "h", "k": 2, **slots})
    e.run()
    return {o.rule for o in e.facts("Out")}


def test_none_slots_discard_the_match(prog):
    assert fired(prog, d=None, f=None) == set()


@pytest.mark.parametrize("d", [1, 2, 3])
def test_values_still_compare(prog, d):
    f = d * 1.0 - 0.5                       # 0.5, 1.5, 2.5 against 1.5
    want = set()
    for name, op in OPS.items():
        holds = {"<": d < 2, "<=": d <= 2, ">": d > 2, ">=": d >= 2}[op]
        fholds = {"<": f < 1.5, "<=": f <= 1.5, ">": f > 1.5, ">=": f >= 1.5}[op]
        if holds:
            want |= {f"var_{name}", f"const_{name}"}
        if fholds:
            want.add(f"float_{name}")
    assert fired(prog, d=d, f=f) == want


def test_one_none_slot_does_not_hide_the_other(prog):
    assert fired(prog, d=3, f=None) == {"var_gt", "var_ge", "const_gt", "const_ge"}
