# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The value interner reclaims compound values no live fact refers to."""
import gc
import textwrap

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine
from predicate.runtime.values import INTERN

GROW = """
    module m

    template Log: state { n: int; xs: list[int] }
    template Held: state { xs: list[int] }

    rule start
    when
      not Log()
    then
      assert Log(n: 0, xs: []) keep
    end

    ## two rules alternate so neither re-fires on a fact it just modified
    rule even
    when
      l = Log(n: n, xs: xs)
      check n % 2 == 0
      check n < {N}
    then
      modify l(n: n + 1, xs: xs + [n])
    end

    rule odd
    when
      l = Log(n: n, xs: xs)
      check n % 2 == 1
      check n < {N}
    then
      modify l(n: n + 1, xs: xs + [n])
    end
"""


def program(tmp_path, n):
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "m.pred").write_text(textwrap.dedent(GROW).replace("{N}", str(n)))
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus = ["m"]\nbudget = 1000000\n')
    path, _diags, proj = build(str(tmp_path))
    return load_program(path, proj.root)


@pytest.fixture
def small_sweeps(monkeypatch):
    monkeypatch.setattr(INTERN, "MIN_SWEEP", 50)
    monkeypatch.setattr(INTERN, "threshold", 50)


def test_interner_stays_bounded(tmp_path, small_sweeps):
    n = 3000
    prog = program(tmp_path, n)
    other = Engine(prog, initial_facts=False)        # another live engine sharing INTERN
    held = other.assert_fact("Held", {"xs": [7, 8, 9]})
    gc.collect()                                     # engines of earlier tests may still be live
    INTERN.sweep()
    base, start = len(INTERN.by_sym), INTERN._next
    e = Engine(prog)
    res = e.run()
    assert len(res.fired) == n + 1
    assert INTERN._next - start >= n - base          # one new value per modification ...
    assert len(INTERN.by_sym) <= 2 * max(50, base + 2) + 10   # ... but the table kept few
    [log] = e.facts("Log")
    assert log.n == n and log.xs == tuple(range(n))
    # the other engine's fact still decodes, and equal values still share its symbol
    assert other.view(held.fact_id).xs == (7, 8, 9)
    assert INTERN.symbol((7, 8, 9)) == other.view(held.fact_id)._fact["xs"]


def test_swept_symbols_are_not_reused(small_sweeps):
    a = INTERN.symbol(("swept-a",))
    INTERN.sweep()
    assert str(a) not in INTERN.by_sym
    b = INTERN.symbol(("swept-b",))
    assert b != a
    assert INTERN.symbol(("swept-a",)) not in (a, b)


def test_slots_keep_their_declared_numeric_types_after_a_float_twin_was_interned(tmp_path):
    """1 and 1.0 share an interned symbol (so equal lists join), so the object behind it has the types of
    whichever was interned first. A list[int] slot must still hand a rule ints (an index must be an int)."""
    INTERN.symbol((1.0, 0.0))                       # a float twin of [1, 0], interned first
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus = ["m"]\n')
    (tmp_path / "m.pred").write_text(textwrap.dedent("""
        module m
        template Pts: state, input { xs: list[int] }
        template Fs: state, input { xs: list[float] }
        template Out: state, output { v: int; w: float }

        rule pick
        when
          Pts(xs: xs)
          Fs(xs: fs)
          let v = xs[xs[0]]
        then
          assert Out(v: v, w: fs[0] + 0.5)
        end
    """))
    path, _d, proj = build(str(tmp_path))
    e = Engine(load_program(path, proj.root))
    e.assert_input("Pts", {"xs": [1, 0]})
    e.assert_input("Fs", {"xs": [1.0, 0.0]})
    INTERN.symbol((1, 0))
    e.run()
    [out] = e.facts("Out")
    assert out.v == 0 and out.w == 1.5
