# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from predicate.compiler import build, load_program
from predicate.errors import CheckFailed
from predicate.runtime.engine import Engine
from predicate.runtime.values import Undefined


def program(tmp_path, extra=""):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text('''module m
template Node: state, input { value: int }
template Other: state, input { value: int }
template Refs: state, input { refs: list[ref[Node]] }
template Nested: state, input { refs: map[str, list[ref[Node]]] }
template Out: state, output { value: int }
rule read
when
 Refs(refs: refs)
then
 assert Out(value: refs[0].value)
end
''' + extra)
    path, _, p = build(str(tmp_path))
    return load_program(path, p.root)


def test_collections_do_not_alias_between_engines(tmp_path):
    p = program(tmp_path)
    a,b = Engine(p),Engine(p)
    na = a.assert_input("Node", {"value":111})
    nb = b.assert_input("Node", {"value":222})
    assert na.fact_id == nb.fact_id
    assert na != nb
    assert len({na,nb}) == 2
    for e,n in ((a,na),(b,nb)):
        e.assert_input("Refs", {"refs":[n]})
        e.assert_input("Nested", {"refs":{"n":[n]}})
        e.run()
    assert a.facts("Out")[0].value == 111
    assert b.facts("Out")[0].value == 222
    assert b.facts("Nested")[0].refs["n"][0].value == 222
    assert a.facts("Refs")[0].refs[0] == na


def test_references_are_live_and_become_undefined_after_retraction(tmp_path):
    e = Engine(program(tmp_path))
    n = e.assert_input("Node", {"value":1})
    r = e.assert_input("Refs", {"refs":[n]})
    e._modify(n,{"value":2})
    assert r.refs[0].value == 2
    e.retract(n)
    with pytest.raises(Undefined): _ = r.refs[0].value


def test_foreign_engine_references_are_rejected(tmp_path):
    p=program(tmp_path)
    a,b=Engine(p),Engine(p)
    node=a.assert_input("Node", {"value":1})
    b.assert_input("Node", {"value":2})
    with pytest.raises((TypeError, ValueError), match="engine"):
        b.assert_input("Nested", {"refs":{"n":[node]}})


def test_typed_reference_collections_compile_from_fact_bindings(tmp_path):
    e = Engine(program(tmp_path, '''
rule pack
when
 n = Node(value: v)
then
 assert Refs(refs: [n])
end
'''))
    e.assert_input("Node", {"value":42})
    e.run()
    assert e.facts("Out")[0].value == 42


def test_wrong_fact_reference_type_is_a_diagnostic(tmp_path):
    with pytest.raises(CheckFailed) as err:
        program(tmp_path, '''
rule wrong
when
 n = Other(value: v)
then
 assert Refs(refs: [n])
end
''')
    assert any(d.code == "P0321" for d in err.value.diags)
