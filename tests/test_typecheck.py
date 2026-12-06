# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The expression type checker (spec §5.1, §14.2 item 3): it catches what it can prove."""
import pytest

from test_diagnostics import codes, compile_src

TEMPLATES = """
    module m
    template Item: state { n: int; name: str; tags: list[str]; pos: tuple[int, int];
                           note: str? = none; p: path = "a/" }
"""


def errs(src):
    return codes(compile_src(TEMPLATES + src), "error")


@pytest.mark.parametrize("label,src,code", [
    ("tuple vs list", 'fn f() -> bool = (1, 2) == [1, 2]', "P0322"),
    ("mixed list", 'fn f() -> list[int] = [1, "two"]', "P0323"),
    ("bad return", 'fn f() -> int = "seven"', "P0321"),
    ("bool is not int", 'fn f() -> int = true', "P0321"),
    ("argument", 'fn g(x: int) -> int = x\nfn f() -> int = g("a")', "P0321"),
    ("str + int", 'fn f() -> str = "a" + 1', "P0322"),
    ("field on a list", 'fn f(xs: list[int]) -> int = xs.n', "P0325"),
    ("position on a list", 'fn f(xs: list[int]) -> int = xs.0', "P0325"),
    ("index a tuple", 'fn f(t: tuple[int, str]) -> int = t[0]', "P0325"),
    ("position out of range", 'fn f(t: tuple[int, str]) -> str = t.2', "P0320"),
    ("if branches", 'fn f(c: bool) -> int = if c then 1 else "x"', "P0321"),
    ("if condition", 'fn f(n: int) -> int = if n then 1 else 2', "P0321"),
    ("fold body", 'fn f(xs: list[int]) -> int = fold(xs, 0, (acc, x) => "s")', "P0321"),
    ("pattern arity", 'fn f(t: tuple[int, int, int]) -> int = let (a, b) = t in a', "P0319"),
    ("pattern on non-tuple", 'fn f(xs: list[int]) -> int = let (a, b) = xs in a', "P0319"),
    ("member type", 'fn f(xs: list[int]) -> bool = "a" in xs', "P0322"),
    ("order mixed", 'fn f() -> bool = 1 < "a"', "P0322"),
    ("none in non-optional", 'fn f() -> int = none', "P0321"),
    ("unknown type", 'fn f(x: Widget) -> int = 1', "P0326"),
    ("glob param from a str var", 'fn g(p: glob) -> bool = "x" matches p\n'
                                  'fn f(s: str) -> bool = g(s)', "P0321"),
])
def test_rejects(label, src, code):
    assert code in errs(src), label


@pytest.mark.parametrize("label,src,code", [
    ("slot value", '''
        rule r
        when
          Item(n: n)
        then
          assert Item(n: "x", name: "a", tags: [], pos: (0, 0)) keep
        end''', "P0321"),
    ("tuple slot given a list", '''
        rule r
        when
          Item(n: n)
        then
          assert Item(n: 1, name: "a", tags: [], pos: [0, 0]) keep
        end''', "P0321"),
    ("check is not bool", '''
        rule r
        when
          Item(n: n)
          check n + 1
        then
          assert Item(n: 1, name: "a", tags: [], pos: (0, 0)) keep
        end''', "P0321"),
    ("slot test type", '''
        rule r
        when
          Item(n: "five")
        then
          assert Item(n: 1, name: "a", tags: [], pos: (0, 0)) keep
        end''', "P0321"),
    ("slot comparison type", '''
        rule r
        when
          Item(name: < 3)
        then
          assert Item(n: 1, name: "a", tags: [], pos: (0, 0)) keep
        end''', "P0302"),
    ("join on different types", '''
        rule r
        when
          Item(n: x)
          Item(name: x)
        then
          assert Item(n: 1, name: "a", tags: [], pos: (0, 0)) keep
        end''', "P0302"),
    ("modify value", '''
        rule r
        when
          i = Item(n: 1)
        then
          modify i(n: "two")
        end''', "P0321"),
])
def test_rejects_in_rules(label, src, code):
    assert code in errs(src), label


def test_accepts_well_typed_program():
    assert errs('''
        fn widths(xs: list[str]) -> list[int] = [len(x) for x in xs]
        fn longest(xs: list[str]) -> str = if len(xs) == 0 then "" else max(xs)
        fn mean(xs: list[int]) -> int =
          let (n, total) = fold(xs, (0, 0), ((n, total), x) => (n + 1, total + x))
          in if n == 0 then 0 else total / n
        fn halves(x: int) -> float = x / 2.0
        fn under_a(p: path) -> bool = p under "a/"
        fn as_path(s: str) -> path = s
        fn glob_ok(s: str) -> bool = s matches g"*.py"
        fn opt(s: str?) -> str = coalesce(s, "-")
        rule r
        when
          i = Item(n: n, name: nm, tags: ts, pos: p)
          check n > 0 and len(ts) < 3
          check "x" in ts
        then
          modify i(n: n + 1, note: none)
          for t in ts {
            if t == nm {
              assert Item(n: p.0 + p.1, name: t, tags: [t], pos: (p.1, p.0), p: "b/") keep
            }
          }
        end
    ''') == []


def test_std_template_slots_are_not_over_reported():
    # Deny's slots are untyped in the spec, so any value is accepted there
    assert errs('''
        rule r
        when
          i = Item(n: n)
        then
          assert Deny(event: i, rule: n, why: [1, 2])
        end
    ''') == []
