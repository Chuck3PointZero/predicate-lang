# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Spec v3.1 additions: conditional and let expressions, fold, line continuation, L0503."""
import textwrap

from predicate.compiler import build, load_program
from predicate.runtime.testing import run_tests
from test_diagnostics import codes, compile_src


def run_project(tmp_path, src, toml='[engine]\nfocus = ["m"]\n'):
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "m.pred").write_text(textwrap.dedent(src))
    (tmp_path / "predicate.toml").write_text(toml)
    path, diags, proj = build(str(tmp_path))
    prog = load_program(path, proj.root)
    results = run_tests(prog, verbose=False)
    failed = [f"{r.test.name}: {r.message}" for r in results if not r.ok]
    assert not failed, failed
    return diags, prog


def test_conditional_let_and_fold(tmp_path):
    run_project(tmp_path, """
        module m

        fn sign(x: int) -> int = if x < 0 then -1 else if x == 0 then 0 else 1

        ## only the chosen branch is evaluated: no division by zero
        fn safe_div(a: int, b: int) -> int = if b == 0 then 0 else a / b

        fn hyp2(a: int, b: int) -> int = let a2 = a * a, b2 = b * b in a2 + b2

        ## in a let binding a top-level `in` ends the value; membership needs parentheses
        fn has(x: int, xs: list[int]) -> bool = let found = (x in xs) in found

        fn total(xs: list[int]) -> int = fold(xs, 0, (acc, x) => acc + x)
        fn rev(xs: list[int]) -> list[int] = fold(xs, [], (acc, x) => [x] + acc)

        test pred sign {
          sign(-5) == -1
          sign(0) == 0
          sign(7) == 1
        }
        test pred safe_div {
          safe_div(7, 0) == 0
          safe_div(7, 2) == 3
        }
        test pred hyp2 {
          hyp2(3, 4) == 25
        }
        test pred has {
          has(2, [1, 2, 3])
          not has(5, [1, 2, 3])
        }
        test pred total {
          total([1, 2, 3, 4]) == 10
          total([]) == 0
        }
        test pred rev {
          rev([1, 2, 3]) == [3, 2, 1]
        }
    """)


def test_line_continuation(tmp_path):
    run_project(tmp_path, """
        module m

        template Item: state { n: int }
        template Big: state  { n: int }

        fn spread(a: int, b: int, c: int) -> int =
          max(a, b, c)
          + min(a, b, c)
          * 2

        fn both(a: bool, b: bool) -> bool = a
          and b

        fn pick(c: bool) -> str = if c then "yes"
          else "no"

        rule big
        when
          Item(n: n)
          check n > 10
            and n < 100
        then
          if n > 50 {
            assert Big(n: n) keep
          }
          else {
            assert Big(n: 0) keep
          }
        end

        test "continued lines" {
          given {
            Item(n: 60)
            Item(n: 20)
            Item(n: 500)
          }
          run
          expect Big(n: 60)
          expect Big(n: 0)
          expect no Big(n: 500)
        }
        test pred spread {
          spread(1, 5, 3) == 7
        }
        test pred both {
          both(true, true)
          not both(true, false)
        }
        test pred pick {
          pick(false) == "no"
        }
    """)


def test_leading_minus_does_not_continue_a_line():
    # ambiguous with unary minus, so `- b` on its own line is a new (invalid) item
    import pytest
    from predicate.errors import PredError
    with pytest.raises(PredError):
        compile_src("""
            module m
            fn f(a: int, b: int) -> int =
              a
              - b
        """)


TSP_LIKE = """
    module exact (strategy: recency)
    template Partial: state { path: list[int]; cost: int }
    template Stats: state   { expanded: int }
    rule expand
    when
      p = Partial(path: path, cost: cost)
      s = Stats(expanded: k)
    then
      retract p
      modify s(expanded: k + 1)
      for c in [1, 2] {
        assert Partial(path: path + [c], cost: cost + c) keep
      }
    end
"""


def test_L0503_counter_in_a_search_rule():
    assert "L0503" in codes(compile_src(TSP_LIKE), "warning")


def test_L0503_not_for_a_consuming_counter_rule():
    d = compile_src("""
        module exact (strategy: recency)
        template Counted: state { kind: str }
        template Stats: state   { expanded: int }
        rule count
        when
          c = Counted(kind: "expanded")
          s = Stats(expanded: e)
        then
          retract c
          modify s(expanded: e + 1)
        end
    """)
    assert "L0503" not in codes(d)


def test_L0503_not_under_breadth():
    assert "L0503" not in codes(compile_src(TSP_LIKE.replace("recency", "breadth")))


def test_tuples(tmp_path):
    run_project(tmp_path, """
        module m

        fn pair(a: int, b: str) -> tuple[int, str] = (a, b)
        fn second(t: tuple[int, str]) -> str = t.1
        fn one(x: int) -> tuple[int] = (x,)

        ## destructuring in let, including nested patterns and `_`
        fn swap(t: tuple[int, int]) -> tuple[int, int] = let (a, b) = t in (b, a)
        fn inner(t: tuple[int, tuple[int, int]]) -> int = let (_, (x, y)) = t in x * y

        ## fold over a tuple state: (count, total) -> mean (integer)
        fn mean(xs: list[int]) -> int =
          let (n, total) = fold(xs, (0, 0), ((n, total), x) => (n + 1, total + x))
          in if n == 0 then 0 else total / n

        ## the smallest (key, index) pair: tuples compare element by element
        fn argmin(xs: list[int]) -> int = min([(xs[i], i) for i in range(len(xs))]).1

        test pred tuples {
          pair(1, "a") == (1, "a")
          second((7, "x")) == "x"
          one(5).0 == 5
          swap((1, 2)) == (2, 1)
          inner((9, (3, 4))) == 12
          mean([2, 4, 9]) == 5
          mean([]) == 0
          argmin([5, 1, 7, 1]) == 1
          (1, (2, 3)).1.0 == 2
        }
    """)


def test_P0319_pattern_arity():
    d = compile_src("""
        module m
        fn f() -> int = let (a, b) = (1, 2, 3) in a
    """)
    assert "P0319" in codes(d)


def test_P0320_tuple_position_out_of_range():
    d = compile_src("""
        module m
        fn f() -> int = (1, 2).5
    """)
    assert "P0320" in codes(d)


def test_P0207_name_bound_twice_in_a_pattern():
    d = compile_src("""
        module m
        fn f(t: tuple[int, int]) -> int = let (a, a) = t in a
    """)
    assert "P0207" in codes(d)
