# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine
from predicate.runtime import ops
equal = getattr(ops, "equal", lambda a,b: a == b)
from predicate.runtime.values import INTERN


def program(tmp_path, literal):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text(f'''module m
template A: state, input {{ x: int }}
template B: state, input {{ x: float }}
template Out: state, output {{ kind: str }}
rule joined
when
 A(x: x)
 B(x: x)
then
 assert Out(kind: "joined")
end
rule compared
when
 A(x: a)
 B(x: b)
 check a == b
then
 assert Out(kind: "compared")
end
rule literal
when
 B(x: {literal:.1f})
then
 assert Out(kind: "literal")
end
''')
    path,_,p=build(str(tmp_path))
    return load_program(path,p.root)


@pytest.mark.parametrize("a,b", [(1,1.0),(0,0.0),(-2,-2.0),(1,2.0),(1,1),
    (2**53, float(2**53)),(2**53+1,float(2**53)), (2**60+1,float(2**60))])
def test_join_check_and_literal_numeric_equality_agree(tmp_path,a,b):
    e=Engine(program(tmp_path,float(a)))
    e.assert_input("A",{"x":a})
    e.assert_input("B",{"x":b})
    e.run()
    kinds={f.kind for f in e.facts("Out")}
    assert ("joined" in kinds) == (a == b)
    assert ("compared" in kinds) == (a == b)
    assert ("literal" in kinds) == (b == float(a))


def test_compound_numeric_values_have_consistent_interned_equality():
    assert INTERN.symbol((1,)) == INTERN.symbol((1.0,))
    assert INTERN.symbol((2**53+1,)) != INTERN.symbol((float(2**53),))
    assert INTERN.symbol((True,)) != INTERN.symbol((1,))
    assert equal((1,2.0),(1.0,2))
    assert not equal((True,),(1,))
    assert not equal(True,1)


def test_int_literal_matches_integer_stored_in_float_slot(tmp_path):
    e=Engine(program(tmp_path,1.0))
    e.assert_input("A",{"x":1})
    e.assert_input("B",{"x":1})
    e.run()
    assert {f.kind for f in e.facts("Out")} == {"joined","compared","literal"}
