# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The HTN planner (examples/htn_planner) against independent oracles.

Random task networks: operators with costs and preconditions, compound tasks with competing
methods of several ordered subtasks, shared subtasks, and cycles. The planner's cost for every
task must equal the true cheapest decomposition, found by exhaustive search; and the tree it
extracts must be a valid decomposition whose parts sum to that cost, with the plan in order.
For networks too large to enumerate, a separate fixpoint oracle (checked against the exhaustive one
on the small ones) takes over.
"""
import os
import random

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONDS = ["c0", "c1", "c2", "c3", "c4"]


@pytest.fixture(scope="module")
def program():
    path, _diags, proj = build(os.path.join(ROOT, "examples", "htn_planner"))
    return load_program(path, proj.root)


class Library:
    def __init__(self, ops, methods, requires, holds):
        self.ops = ops                  # name -> cost
        self.methods = methods          # id -> (task, cost, [subtasks])
        self.requires = requires        # target -> [conds]
        self.holds = set(holds)
        self.by_task = {}
        for m, (task, _c, _subs) in methods.items():
            self.by_task.setdefault(task, []).append(m)
        self.tasks = sorted(self.by_task)

    def usable(self, target):
        return all(c in self.holds for c in self.requires.get(target, []))


def random_library(rnd, n_ops, n_tasks, max_methods=3, max_subs=4, p_req=0.25):
    ops = {f"op{i}": rnd.randint(1, 30) for i in range(n_ops)}
    tasks = [f"T{i}" for i in range(n_tasks)]
    methods, requires = {}, {}
    for t in tasks:
        for j in range(rnd.randint(1, max_methods)):
            mid = f"{t}.m{j}"
            subs = [rnd.choice(list(ops) + tasks) for _ in range(rnd.randint(1, max_subs))]
            methods[mid] = (t, rnd.randint(0, 5), subs)
            if rnd.random() < p_req:
                requires[mid] = [rnd.choice(CONDS)]
    for o in ops:
        if rnd.random() < p_req:
            requires[o] = [rnd.choice(CONDS)]
    holds = [c for c in CONDS if rnd.random() < 0.7]
    return Library(ops, methods, requires, holds)


# ---- oracle 1: exhaustive search over decompositions (small networks) -------------------------

def best_exhaustive(lib, task, stack=frozenset()):
    """Cheapest cost to carry out `task`, trying every method. A task never needs to be tried inside
    itself: with non-negative costs, dropping the outer occurrence is never worse."""
    if task in lib.ops:
        return lib.ops[task] if lib.usable(task) else None
    if task in stack:
        return None
    best = None
    for m in lib.by_task.get(task, []):
        if not lib.usable(m):
            continue
        _t, cost, subs = lib.methods[m]
        total = cost
        for s in subs:
            c = best_exhaustive(lib, s, stack | {task})
            if c is None:
                total = None
                break
            total += c
        if total is not None and (best is None or total < best):
            best = total
    return best


# ---- oracle 2: fixpoint, Bellman-Ford style (any size) ----------------------------------------

def best_fixpoint(lib):
    cost = {o: c for o, c in lib.ops.items() if lib.usable(o)}
    changed = True
    while changed:
        changed = False
        for m, (task, mcost, subs) in lib.methods.items():
            if not lib.usable(m) or any(s not in cost for s in subs):
                continue
            total = mcost + sum(cost[s] for s in subs)
            if total < cost.get(task, float("inf")):
                cost[task] = total
                changed = True
    return cost


# ---- driving the planner ----------------------------------------------------------------------

def plan(program, lib, goals):
    e = Engine(program)
    for o, c in lib.ops.items():
        e.assert_fact("Operator", dict(name=o, cost=c))
    for m, (task, c, subs) in lib.methods.items():
        e.assert_fact("Method", dict(id=m, task=task, cost=c, subs=len(subs)))
        for k, s in enumerate(subs, 1):
            e.assert_fact("Sub", dict(method=m, seq=k, task=s))
    for target, conds in lib.requires.items():
        for c in conds:
            e.assert_fact("Requires", dict(target=target, cond=c))
    for c in lib.holds:
        e.assert_fact("Holds", dict(cond=c))
    for g in goals:
        e.assert_fact("Goal", dict(id=f"g:{g}", task=g))
    result = e.run(5_000_000)
    assert not result.budget_hit
    return e


def rows(engine, template, **where):
    out = [dict(f.slots) for f in engine.facts(template)]
    return [r for r in out if all(r.get(k) == v for k, v in where.items())]


def check_tree(engine, lib, goal_task):
    """Walk the extracted tree from the root: every node must be a legitimate step of a legitimate
    decomposition. Returns (cost, leaves in plan order)."""
    goal = f"g:{goal_task}"
    nodes = {r["path"]: r for r in rows(engine, "Node", goal=goal)}
    assert nodes["1"]["task"] == goal_task

    def walk(path):
        node = nodes[path]
        if node["via"] == "":
            assert node["task"] in lib.ops and lib.usable(node["task"])
            return lib.ops[node["task"]], [path]
        task, mcost, subs = lib.methods[node["via"]]
        assert task == node["task"] and lib.usable(node["via"])
        total, leaves = mcost, []
        for k, s in enumerate(subs, 1):
            child = f"{path}.{100 + k}"
            assert nodes[child]["task"] == s, "children are not the method's subtasks, in order"
            c, l = walk(child)
            total += c
            leaves += l
        return total, leaves

    cost, leaves = walk("1")
    assert len(nodes) == _count(nodes, "1"), "nodes outside the tree"
    steps = sorted(rows(engine, "PlanStep", goal=goal), key=lambda r: r["path"])
    assert [s["path"] for s in steps] == leaves, "plan steps are not the leaves in execution order"
    assert [s["op"] for s in steps] == [nodes[p]["task"] for p in leaves]
    return cost, [s["op"] for s in steps]


def _count(nodes, path):
    return 1 + sum(_count(nodes, p) for p in nodes if p.rsplit(".", 1)[0] == path and p != path)


@pytest.mark.parametrize("seed", range(40))
def test_costs_and_plans_match_exhaustive_search(program, seed):
    rnd = random.Random(seed)
    lib = random_library(rnd, n_ops=rnd.randint(4, 8), n_tasks=rnd.randint(3, 6))
    e = plan(program, lib, lib.tasks)
    fixpoint = best_fixpoint(lib)
    for t in lib.tasks:
        truth = best_exhaustive(lib, t)
        assert fixpoint.get(t) == truth, "the two oracles disagree"      # the oracles check each other
        got = rows(e, "Cost", task=t)
        if truth is None:
            assert not got and rows(e, "Impossible", goal=f"g:{t}")
            assert not rows(e, "Node", goal=f"g:{t}")
        else:
            assert got and got[0]["cost"] == truth
            cost, _ops = check_tree(e, lib, t)
            assert cost == truth, "the extracted plan does not add up to the cheapest cost"


@pytest.mark.parametrize("seed,n_ops,n_tasks", [(101, 40, 60), (102, 80, 150)])
def test_large_networks_match_the_fixpoint_oracle(program, seed, n_ops, n_tasks):
    rnd = random.Random(seed)
    lib = random_library(rnd, n_ops, n_tasks, max_methods=4, max_subs=4, p_req=0.1)
    goals = rnd.sample(lib.tasks, 10)
    e = plan(program, lib, goals)
    truth = best_fixpoint(lib)
    for t in lib.tasks:
        got = rows(e, "Cost", task=t)
        assert (got[0]["cost"] if got else None) == truth.get(t)
    for g in goals:
        if g in truth:
            assert check_tree(e, lib, g)[0] == truth[g]


def test_a_world_change_replans_to_the_new_optimum(program):
    rnd = random.Random(5)
    lib = random_library(rnd, 8, 5)
    e = plan(program, lib, lib.tasks)
    for c in CONDS:                                    # make the world richer, one fact at a time
        if c in lib.holds:
            continue
        lib.holds.add(c)
        e.assert_fact("Holds", dict(cond=c))
        e.run(5_000_000)
        for t in lib.tasks:
            truth = best_exhaustive(lib, t)
            got = rows(e, "Cost", task=t)
            assert (got[0]["cost"] if got else None) == truth
            if truth is not None:
                assert check_tree(e, lib, t)[0] == truth
