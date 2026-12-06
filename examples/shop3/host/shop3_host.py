"""Run one planning request on the SHOP3 port and read back the result.

    from shop_host import load, plan
    result = plan(load(), "basic", [("swap", ["banjo", "kiwi"], [])], init)

A plan is a list of (op, args, nums) in execution order; `result["plans"]` lists them in the
order they were found.
"""
from __future__ import annotations

import os

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_PROGRAM = None


def load():
    global _PROGRAM
    if _PROGRAM is None:
        path, _diags, proj = build(ROOT)
        _PROGRAM = load_program(path, proj.root)
    return _PROGRAM


def atom(pred, *args):
    """A SHOP atom: symbols first, then at most one trailing number, as in `(distance a b 2)`."""
    if args and isinstance(args[-1], (int, float)) and not isinstance(args[-1], bool):
        return (pred, [str(a) for a in args[:-1]], float(args[-1]))
    return (pred, [str(a) for a in args], None)


def task(name, *args):
    """A SHOP task: symbolic arguments, then numeric ones, as in `(pay-driver 13.5)`."""
    syms = [str(a) for a in args if not isinstance(a, (int, float))]
    nums = [float(a) for a in args if isinstance(a, (int, float))]
    return (name, syms, nums)


def _ops(ops):
    return [(o[1], list(o[2]), list(o[3])) for o in ops]


def plan(prog, domain, tasks, init, *, mode="first", limit=1, root="ordered", name="p", budget=None,
         firings=None):
    e = Engine(prog)
    if budget is not None:
        e.assert_fact("Budget", {"plan": name, "max_depth": budget[0], "max_backtracks": budget[1]})
    e.assert_fact("PlanRequest", {"plan": name, "domain": domain, "tasks": tasks, "init": init,
                                  "mode": mode, "limit": limit, "root": root})
    res = e.run(firings)
    [p] = e.facts("Plan")
    [spent] = e.facts("Spent")
    sols = sorted(e.facts("Solution"), key=lambda f: f.n)
    plans = [_ops(s.ops) for s in sols]
    costs = [s.cost for s in sols]
    world = sorted((h.pred, tuple(h.args), h.val) for h in e.facts("Holds") if h.deleted is None)
    return {"status": p.status, "plans": plans, "costs": costs, "backtracks": spent.backtracks,
            "fired": len(res.fired), "world": world, "engine": e}


def expansions(r):
    """SHOP's count: 1 + every task reduced + every operator applied, undone ones included, but not an
    operator that a protection rejects (SHOP3 never counts it). Counted by the engine (Spent)."""
    [spent] = r["engine"].facts("Spent")
    return 1 + spent.commits - spent.rejected
