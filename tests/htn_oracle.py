# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Shared checking code for the stateful HTN planners (examples/htn_state, examples/htn_travel).

An oracle, an exhaustive memoised search over (world, remaining tasks) in plain Python that shares no
code with the rules, and a replay interpreter that re-executes a reported plan step by step. Both work
on a `Library` of operators and methods, which can be read back from an engine.
"""
import heapq

from predicate.runtime.engine import Engine

class Library:
    def __init__(self, ops, methods):
        self.ops = ops            # name -> dict(cost, pre, add, del, pay, earn)
        self.methods = methods    # id -> dict(task, cost, pre, subs)
        self.by_task = {}
        for mid, m in methods.items():
            self.by_task.setdefault(m["task"], []).append(mid)


def apply_op(op, state, money):
    new = frozenset((state - set(op["del"])) | set(op["add"]))
    return new, money - op["pay"] + op["earn"]


def can_apply(op, state, money):
    return set(op["pre"]) <= state and money >= op["pay"]


def oracle_full(lib, state, money, tasks):
    """Cheapest cost to carry out `tasks` in order from this world, and the most money that can be left
    at that cost, as (cost, money_left); or None if it cannot be done.

    Dijkstra over (world, remaining tasks) with a heap: a different algorithm from the planner's in-place
    relaxation, and one that copes with libraries whose worlds repeat (a leg out and a leg back)."""
    start = (frozenset(state), money, tuple(tasks))
    best = {start: 0}
    heap = [(0, 0, start)]
    tick = 1
    answer = None                                   # (cost, money left) of the cheapest finished points
    while heap:
        cost, _t, node = heapq.heappop(heap)
        if cost > best.get(node, float("inf")):
            continue
        if answer is not None and cost > answer[0]:
            break
        st, m, ts = node
        if not ts:
            if answer is None or (cost, -m) < (answer[0], -answer[1]):
                answer = (cost, m)
            continue
        head, rest = ts[0], ts[1:]
        nexts = []
        if head in lib.ops:
            op = lib.ops[head]
            if can_apply(op, st, m):
                s2, m2 = apply_op(op, st, m)
                nexts.append((cost + op["cost"], (s2, m2, rest)))
        else:
            for mid in lib.by_task.get(head, []):
                meth = lib.methods[mid]
                if set(meth["pre"]) <= st:
                    nexts.append((cost + meth["cost"], (st, m, tuple(meth["subs"]) + rest)))
        for c2, nxt in nexts:
            if c2 < best.get(nxt, float("inf")):
                best[nxt] = c2
                heapq.heappush(heap, (c2, tick, nxt))
                tick += 1
    return answer


def oracle(lib, state, money, tasks):
    """Cheapest cost to carry out `tasks` in order from this world, or None."""
    r = oracle_full(lib, state, money, tasks)
    return None if r is None else r[0]


def replay(lib, state, money, tasks, steps):
    """Re-execute a trace of ('op'|'method', name) steps. Returns (cost, world, money)."""
    state, stack, cost = frozenset(state), list(tasks), 0
    for kind, name in steps:
        head = stack[0]
        if kind == "op":
            op = lib.ops[name]
            assert head == name, f"step {name} is not the next task ({head})"
            assert can_apply(op, state, money), f"{name} is not applicable"
            state, money = apply_op(op, state, money)
            cost += op["cost"]
            stack.pop(0)
        else:
            m = lib.methods[name]
            assert m["task"] == head, f"method {name} does not decompose {head}"
            assert set(m["pre"]) <= state, f"method {name} is not applicable"
            cost += m["cost"]
            stack[:1] = list(m["subs"])
    assert not stack, "the plan leaves tasks undone"
    return cost, state, money


# ---- driving the planner ----------------------------------------------------------------------

def solve(program, lib, goals, budget=20_000_000):
    """goals: {id: (tasks, state, money)}. Returns the engine after running."""
    e = Engine(program)
    for name, o in lib.ops.items():
        e.assert_fact("Operator", dict(name=name, cost=o["cost"], pre=o["pre"], add=o["add"],
                                       **{"del": o["del"]}, pay=o["pay"], earn=o["earn"]))
    for mid, m in lib.methods.items():
        e.assert_fact("Method", dict(id=mid, task=m["task"], cost=m["cost"], pre=m["pre"], subs=m["subs"]))
    for gid, (tasks, state, money) in goals.items():
        e.assert_fact("Goal", dict(id=gid, tasks=list(tasks), state=sorted(state), money=money))
    result = e.run(budget)
    assert not result.budget_hit
    return e


def rows(engine, template, **where):
    out = [dict(f.slots) for f in engine.facts(template)]
    return [r for r in out if all(r.get(k) == v for k, v in where.items())]


def trace_steps(engine, goal):
    steps = sorted(rows(engine, "Trace", goal=goal), key=lambda r: -r["back"])
    assert [r["back"] for r in steps] == list(range(len(steps) - 1, -1, -1)), "the trace has gaps"
    return [tuple(r["step"].split(":", 1)) for r in steps]


def check_goal(engine, lib, gid, tasks, state, money):
    full = oracle_full(lib, state, money, tasks)
    plan = rows(engine, "Plan", goal=gid)
    if full is None:
        assert not plan and rows(engine, "Impossible", goal=gid)
        return None
    truth, most_money = full
    assert len(plan) == 1 and plan[0]["cost"] == truth
    assert plan[0]["money"] == most_money, "not the plan that leaves the most money among the cheapest"
    cost, world, left = replay(lib, state, money, tasks, trace_steps(engine, gid))
    assert cost == truth, "the reported steps do not add up to the cheapest cost"
    assert sorted(world) == list(plan[0]["state"]) and left == plan[0]["money"]
    return truth


def library_from_engine(engine):
    """The operators and methods an engine was loaded with (from its domain/ facts)."""
    ops = {r["name"]: dict(cost=r["cost"], pre=r["pre"], add=r["add"], **{"del": r["del"]},
                           pay=r["pay"], earn=r["earn"]) for r in rows(engine, "Operator")}
    methods = {r["id"]: dict(task=r["task"], cost=r["cost"], pre=r["pre"], subs=r["subs"])
               for r in rows(engine, "Method")}
    return Library(ops, methods)
