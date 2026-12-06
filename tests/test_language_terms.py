# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Terms: the builtins match, subst and variables.

A term is a string of ':'-separated tokens ("leg:bus:HOME:STN"); in a pattern, a token such as ?B is a
variable and a lone ? matches anything. These builtins let a program say a rule once for many ground
cases (the basis for parameterised tasks) without any change to how rules are matched.
"""
import random
import textwrap

import pytest

from predicate.compiler import build, load_program
from predicate.errors import CheckFailed
from predicate.runtime import ops
from predicate.runtime.testing import run_tests
from predicate.runtime.values import Undefined
from test_diagnostics import codes, compile_src


def run_project(tmp_path, src):
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "m.pred").write_text(textwrap.dedent(src))
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus = ["m"]\n')
    try:
        path, diags, proj = build(str(tmp_path))
    except CheckFailed as e:
        pytest.fail("; ".join(f"{d.code} {d.message} at {d.span}" for d in e.diags))
    prog = load_program(path, proj.root)
    results = run_tests(prog, verbose=False)
    failed = [f"{r.test.name}: {r.message}" for r in results if not r.ok]
    assert not failed, failed
    return diags


# ---- the functions themselves ---------------------------------------------------------------

def test_match_binds_variables():
    assert dict(ops.term_match("reach:?B", "reach:CITY")) == {"B": "CITY"}
    assert dict(ops.term_match("leg:?M:?A:?Z", "leg:bus:HOME:STN")) == {"M": "bus", "A": "HOME", "Z": "STN"}
    assert dict(ops.term_match("fixed:term", "fixed:term")) == {}


def test_match_is_undefined_unless_the_shapes_and_constants_agree():
    for pattern, term in [("a:?X", "a"), ("a:?X", "a:b:c"), ("a:b", "a:c"), ("a:b", "z:b"), ("?X:b", "a:c")]:
        with pytest.raises(Undefined):
            ops.term_match(pattern, term)


def test_a_repeated_variable_must_agree():
    assert dict(ops.term_match("road:?A:?A", "road:X:X")) == {"A": "X"}
    with pytest.raises(Undefined):
        ops.term_match("road:?A:?A", "road:X:Y")


def test_match_extends_existing_bindings_and_checks_them():
    b = ops.term_match("reach:?B", "reach:CITY")
    both = ops.term_match("at:?A", "at:HOME", b)
    assert dict(both) == {"B": "CITY", "A": "HOME"} and dict(b) == {"B": "CITY"}      # the input is untouched
    assert dict(ops.term_match("goal:?B", "goal:CITY", b)) == {"B": "CITY"}
    with pytest.raises(Undefined):
        ops.term_match("goal:?B", "goal:HOME", b)


def test_a_lone_question_mark_matches_anything_and_binds_nothing():
    assert dict(ops.term_match("leg:?:?A:?", "leg:bus:HOME:STN")) == {"A": "HOME"}


def test_matching_is_one_way():
    assert dict(ops.term_match("a:?X", "a:?Y")) == {"X": "?Y"}      # the term is taken literally


def test_subst_replaces_variables():
    b = ops.term_match("leg:?M:?A:?Z", "leg:bus:HOME:STN")
    assert ops.term_subst("?M:?A:?Z", b) == "bus:HOME:STN"
    assert ops.term_subst("reach:?Z", b) == "reach:STN"
    assert ops.term_subst("no:variables", b) == "no:variables"


def test_subst_is_undefined_for_an_unbound_variable():
    with pytest.raises(Undefined):
        ops.term_subst("reach:?B", {"A": "x"})
    with pytest.raises(Undefined):
        ops.term_subst("reach:?", {})


def test_variables_lists_names_in_order_without_repeats():
    assert ops.term_variables("a:?X:b:?Y:?X:?") == ("X", "Y")
    assert ops.term_variables("a:b") == ()


def test_matching_then_substituting_the_pattern_gives_the_term_back():
    rnd = random.Random(0)
    tokens = ["A", "B", "HOME", "x1", "bus"]
    for _ in range(300):
        n = rnd.randint(1, 5)
        term = ":".join(rnd.choice(tokens) for _ in range(n))
        pattern = ":".join(("?" + t if rnd.random() < 0.5 else t) for t in term.split(":"))
        try:
            b = ops.term_match(pattern, term)
        except Undefined:
            continue                       # a variable that is repeated with different tokens
        assert ops.term_subst(pattern, b) == term


# ---- in a program ---------------------------------------------------------------------------

def test_builtins_in_functions_and_rules(tmp_path):
    run_project(tmp_path, """
        module m

        template Fact: state { text: str; key (text) }
        template Seen: state, output { text: str }

        fn instance(schema: str, fact: str) -> str = subst(schema, match(schema, fact))
        fn vars_of(t: str) -> list[str] = variables(t)

        test pred instance {
          instance("leg:?M:?A:?Z", "leg:bus:HOME:STN") == "leg:bus:HOME:STN"
          subst("go:?Z:from:?A", match("leg:?M:?A:?Z", "leg:bus:HOME:STN")) == "go:STN:from:HOME"
          match("reach:?B", "reach:CITY")["B"] == "CITY"
          len(match("leg:?M:?A:?Z", "leg:bus:HOME:STN")) == 3
          vars_of("a:?X:?Y:?X") == ["X", "Y"]
        }

        ## a rule fires only for the facts the pattern matches, with the variables bound
        rule reaching
        when
          Fact(text: f)
          let b = match("reach:?B", f)
        then
          assert Seen(text: subst("arrived:?B", b))
        end

        test "undefined means the rule does not fire for that fact" {
          given {
            Fact(text: "reach:CITY")
            Fact(text: "reach:AIRPORT")
            Fact(text: "leave:CITY")
            Fact(text: "reach:too:long")
          }
          run
          expect Seen(text: "arrived:CITY")
          expect Seen(text: "arrived:AIRPORT")
          expect no Seen(text: "arrived:leave")
        }
    """)


def test_bindings_join_across_facts(tmp_path):
    run_project(tmp_path, """
        module m

        template Fact: state { text: str; key (text) }
        template Where: state, output { text: str }

        ## the second fact must agree with the first on ?A
        rule reachable_leg
        when
          Fact(text: here)
          let b1 = match("at:?A", here)
          Fact(text: leg)
          let b2 = match("leg:?M:?A:?Z", leg, b1)
        then
          assert Where(text: subst("?M:?A:?Z", b2))
        end

        test "only the leg that starts where we are" {
          given {
            Fact(text: "at:HOME")
            Fact(text: "leg:bus:HOME:STN")
            Fact(text: "leg:taxi:HOME:CITY")
            Fact(text: "leg:bus:AIRPORT:CITY")
          }
          run
          expect Where(text: "bus:HOME:STN")
          expect Where(text: "taxi:HOME:CITY")
          expect no Where(text: "bus:AIRPORT:CITY")
        }
    """)


# ---- the checker ----------------------------------------------------------------------------

@pytest.mark.parametrize("call", ['match("a:?X")', 'match("a", "b", {}, 1)', 'subst("a")', 'variables()',
                                  'variables("a", "b")'])
def test_wrong_arity_is_diagnosed(call):
    ds = compile_src(f"""
        module guard
        use vocab.*
        rule protect
        when
         e = ProposedEdit(path: p)
         check defined({call})
        then
         assert Deny(event: e, rule: "R", why: "x")
        end
    """)
    assert "P0308" in codes(ds, "error"), ds


@pytest.mark.parametrize("expr", ["match(1, \"a\")", "subst(\"a:?X\", 3)", "variables(5)", "match(\"a\", \"b\", 7)"])
def test_wrong_argument_types_are_diagnosed(expr):
    ds = compile_src(f"""
        module guard
        fn bad() -> bool = defined({expr})
    """)
    assert [d for d in ds if d.severity == "error"], expr


def test_result_types_are_checked():
    ok = compile_src('''
        module guard
        fn good(f: str) -> str = subst("x:?B", match("x:?B", f))
        fn names(t: str) -> list[str] = variables(t)
    ''')
    assert not [d for d in ok if d.severity == "error"], ok
    bad = compile_src('''
        module guard
        fn wrong(f: str) -> int = subst("x:?B", match("x:?B", f))
    ''')
    assert [d for d in bad if d.severity == "error"]


# ---- nested terms: s-expressions, a tail, two-way unification --------------------------------------------

def U(a, b, bindings=None):
    return dict(ops.unify(a, b, bindings))


def test_match_nested():
    assert dict(ops.term_match("(on ?x (clear ?y))", "(on a (clear b))")) == {"x": "a", "y": "b"}
    assert dict(ops.term_match("(?h . ?t)", "(a b c)")) == {"h": "a", "t": "(b c)"}
    assert dict(ops.term_match("(a . ?t)", "(a)")) == {"t": "()"}
    assert dict(ops.term_match("(f ?x ?x)", "(f (g a) (g a))")) == {"x": "(g a)"}
    assert dict(ops.term_match("(f ? ?y)", "(f (z) b)")) == {"y": "b"}
    for pattern, term in [("(f ?x ?x)", "(f a b)"), ("(f ?x)", "(f a b)"), ("(f a)", "(f b)"),
                          ("(f (g ?x))", "(f h)"), ("(a b . ?t)", "(a)")]:
        with pytest.raises(Undefined):
            ops.term_match(pattern, term)


def test_match_is_one_way_for_nested_terms_too():
    assert dict(ops.term_match("(a ?x)", "(a ?y)")) == {"x": "?y"}      # the term is taken literally


def test_unify_variables_on_both_sides():
    assert U("(f ?x b)", "(f a ?y)") == {"x": "a", "y": "b"}
    assert U("(f ?x ?x)", "(f ?y a)") == {"x": "a", "y": "a"}
    assert U("(f ?x (g ?y))", "(f (h ?z) (g c))") == {"x": "(h ?z)", "y": "c"}
    assert U("a", "a") == {}
    assert U("?x", "(a b)") == {"x": "(a b)"}


def test_unify_tails():
    assert U("(?h . ?t)", "(a b c)") == {"h": "a", "t": "(b c)"}
    assert U("(a . ?t)", "(a)") == {"t": "()"}
    assert U("(a b . ?t)", "(?x . ?u)") == {"x": "a", "u": "(b . ?t)"}
    assert U("(?x . ?t)", "(a . ?u)") == {"x": "a", "t": "?u"}
    assert U("(a . ?t)", "(a b . ?u)") == {"t": "(b . ?u)"}


def test_unify_fails_when_it_should():
    for a, b in [("(f a)", "(f b)"), ("(f a)", "(f a b)"), ("(f ?x)", "(f (g ?x))"),   # occurs check
                 ("(a b)", "(a . ?t ?u)"), ("(a)", "b"), ("(a b)", "(a)"), ("(?x ?x)", "(a b)")]:
        with pytest.raises(Undefined):
            ops.unify(a, b)


def test_unify_extends_given_bindings():
    b = ops.unify("(f ?x)", "(f a)")
    assert U("(g ?x ?y)", "(g ?z b)", b) == {"x": "a", "y": "b", "z": "a"}
    with pytest.raises(Undefined):
        ops.unify("(g ?x)", "(g b)", b)


def test_unify_flat_terms_are_rows_of_atoms():
    assert U("reach:?B", "reach:CITY") == {"B": "CITY"}
    assert U("a:?X:c", "a:b:?Y") == {"X": "b", "Y": "c"}
    with pytest.raises(Undefined):
        ops.unify("a:?X", "a:b:c")


def test_subst_nested_and_splice():
    b = ops.unify("(on ?x ?y)", "(on a (c d))")
    assert ops.term_subst("(goal ?y ?x)", b) == "(goal (c d) a)"
    t = ops.unify("(?h . ?t)", "(a b c)")
    assert ops.term_subst("(g . ?t)", t) == "(g b c)"
    assert ops.term_subst("(?t ?h)", t) == "((b c) a)"
    with pytest.raises(Undefined):
        ops.term_subst("(f ?missing)", t)
    with pytest.raises(Undefined):
        ops.term_subst("(f . ?h)", t)                   # a tail must be bound to a list


def test_variables_nested():
    assert ops.term_variables("(f ?x (g ?y ?x) . ?t)") == ("x", "y", "t")
    assert ops.term_variables("(f a b)") == ()


def test_list_helpers():
    assert ops.term_items("(a (b c) d)") == ("a", "(b c)", "d")
    assert ops.term_items("()") == ()
    assert ops.term_list(["a", "(b c)"]) == "(a (b c))"
    assert ops.term_head("(a b)") == "a" and ops.term_tail("(a b c)") == "(b c)"
    assert ops.term_cons("a", "(b)") == "(a b)" and ops.term_cons("a", "()") == "(a)"
    assert ops.term_cons("a", "?t") == "(a . ?t)"
    for f, arg in [(ops.term_items, "(a . ?t)"), (ops.term_items, "a"), (ops.term_head, "()"),
                   (ops.term_tail, "()")]:
        with pytest.raises(Undefined):
            f(arg)
    with pytest.raises(Undefined):
        ops.term_cons("a", "b")


def test_canonical_form():
    assert ops.term_list(["a"]) == "(a)"
    assert ops.term_subst("(  f   ?x )", {"x": "a"}) == "(f a)"
    assert ops.term_match("(a . (b c))", "(a b c)") == {}


def test_malformed_nested_terms_are_undefined():
    for bad in ["(a b", "a b)", "(a . )", "(. a)", "(a . b c)", "(a . b . c)", "()x"]:
        with pytest.raises(Undefined):
            ops.term_items(bad)


def test_nested_terms_in_a_program(tmp_path):
    """A goal list walked without recursion: the shape SHOP3's blocks world needs."""
    run_project(tmp_path, """
        module m

        template Goals: state { list: str; key (list) }
        template Todo: state, output { goal: str }
        template Rest: state, output { list: str }

        fn all_true(gs: str, holds: list[str]) -> bool = all(g in holds for g in term_items(gs))
        fn first_goal(gs: str) -> str = term_head(gs)

        ## take a goal list apart: (?g . ?rest), the way assert-goals does
        rule split
        when
          Goals(list: l)
          let b = match("(?g . ?rest)", l)
        then
          assert Todo(goal: b["g"])
          assert Rest(list: b["rest"])
        end

        test "destructuring a list term" {
          given { Goals(list: "((on a b) (on b c))") }
          run
          expect Todo(goal: "(on a b)")
          expect Rest(list: "((on b c))")
        }

        test pred all_true {
          all_true("((on a b) (on b c))", ["(on a b)", "(on b c)", "(clear a)"])
          not all_true("((on a b) (on c d))", ["(on a b)"])
          all_true("()", [])
        }

        test pred first_goal {
          first_goal("((on a b) (on b c))") == "(on a b)"
          unify("(on ?x (clear ?y))", "(on a ?z)")["x"] == "a"
          subst("(done . ?r)", match("(?h . ?r)", "(a b c)")) == "(done b c)"
          term_list(term_items("(a b)")) == "(a b)"
          term_cons("x", term_tail("(a b c)")) == "(x b c)"
        }
    """)


@pytest.mark.parametrize("term,tail", [
    ("(a)", "()"),
    ("(a b c)", "(b c)"),
    ("(a . ?rest)", "?rest"),
    ("(a b . ?rest)", "(b . ?rest)"),
    ("((a . ?nested) (b c) . ?rest)", "((b c) . ?rest)"),
    ("(() . ?rest)", "?rest"),
])
def test_head_tail_cons_roundtrip(term, tail):
    assert ops.term_tail(term) == tail
    assert ops.term_cons(ops.term_head(term), tail) == term
    assert ops.unify(ops.term_cons(ops.term_head(term), tail), term) == {}


def test_empty_prefix_variable_binding_uses_canonical_rendering():
    assert ops.term_match("(a . ?tail)", "(a . ?rest)") == {"tail": "?rest"}
    assert ops.term_cons("a", ops.term_tail("(a . ?rest)")) == "(a . ?rest)"
    assert ops.term_subst("(a . ?rest)", {"rest": "(b c)"}) == "(a b c)"


@pytest.mark.parametrize("bad", ["()", "atom", "(. ?rest)", "(a . ?rest extra)"])
def test_tail_still_rejects_empty_and_malformed_terms(bad):
    with pytest.raises(Undefined):
        ops.term_tail(bad)
