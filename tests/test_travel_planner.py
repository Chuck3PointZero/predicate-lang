# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The travel planner (examples/travel_planner) against an independent oracle.

Random transport networks; Dijkstra computes the true cheapest cost. The planner's cost must
match it, and the plan it builds (a tree of subgoals, one leg each) must be a connected chain
from the origin to the destination whose legs sum to that cost. After a leg on the chosen route
is reported failed, the replanned cost must match Dijkstra on the network without that leg.
"""
import heapq
import os
import random

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def program():
    path, _diags, proj = build(os.path.join(ROOT, "examples", "travel_planner"))
    return load_program(path, proj.root)


def network(n, outdeg, seed):
    """A ring (so every place is reachable) plus random shortcuts: (from, to, cost)."""
    rnd = random.Random(seed)
    legs = [(i, (i + 1) % n, rnd.randint(40, 60)) for i in range(n)]
    for a in range(n):
        for _ in range(outdeg - 1):
            b = rnd.randrange(n)
            if b != a:
                legs.append((a, b, rnd.randint(5, 60)))
    return legs


def dijkstra(legs, s, t, banned=frozenset()):
    adj = {}
    for i, (a, b, c) in enumerate(legs):
        if i not in banned:
            adj.setdefault(a, []).append((b, c))
    dist, pq = {s: 0}, [(0, s)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        for v, c in adj.get(u, []):
            if d + c < dist.get(v, float("inf")):
                dist[v] = d + c
                heapq.heappush(pq, (d + c, v))
    return dist.get(t)


def planner(program, legs, origin, target):
    e = Engine(program)
    for i, (a, b, c) in enumerate(legs):
        name = f"leg{i}"
        e.assert_fact("Script", dict(name=name, cost=c, clears=f"at n{a}"))
        e.assert_fact("Needs", dict(script=name, cond=f"at n{a}"))
        e.assert_fact("Result", dict(script=name, cond=f"at n{b}"))
        e.assert_fact("Step", dict(script=name, seq=1, action="go", object=f"n{b}"))
    e.assert_fact("Holds", dict(agent="ann", cond=f"at n{origin}"))
    e.assert_fact("Goal", dict(id="trip", agent="ann", cond=f"at n{target}"))
    result = e.run(2_000_000)
    assert not result.budget_hit
    return e


def slots(engine, template, **where):
    rows = [dict(f.slots) for f in engine.facts(template)]
    return [r for r in rows if all(r.get(k) == v for k, v in where.items())]


def chosen_legs(engine, legs):
    """Walk the plan tree from the top goal to the innermost subgoal: the legs, origin first."""
    chain, goal = [], "trip"
    while True:
        [plan] = slots(engine, "Plan", goal=goal)
        index = int(plan["script"].removeprefix("leg"))
        chain.append(index)
        a = legs[index][0]
        sub = f"{goal}/at n{a}"
        if not slots(engine, "Goal", id=sub):
            break
        goal = sub
    return list(reversed(chain))


def check_chain(chain, legs, origin, target):
    place = origin
    for i in chain:
        a, b, _ = legs[i]
        assert a == place, "legs are not connected"
        place = b
    assert place == target
    return sum(legs[i][2] for i in chain)


@pytest.mark.parametrize("n,outdeg,seed", [(8, 3, 1), (20, 4, 2), (40, 4, 3), (80, 5, 4), (200, 6, 5)])
def test_cost_and_plan_match_dijkstra(program, n, outdeg, seed):
    legs = network(n, outdeg, seed)
    target = n - 1
    e = planner(program, legs, 0, target)
    best = dijkstra(legs, 0, target)
    [cost] = slots(e, "Cost", root="trip", cond=f"at n{target}")
    assert cost["cost"] == best
    assert check_chain(chosen_legs(e, legs), legs, 0, target) == best
    assert not slots(e, "NoPlan")


@pytest.mark.parametrize("n,outdeg,seed", [(20, 4, 2), (80, 5, 4), (200, 6, 5)])
def test_replan_after_a_failed_leg_matches_dijkstra(program, n, outdeg, seed):
    legs = network(n, outdeg, seed)
    target = n - 1
    e = planner(program, legs, 0, target)
    first = chosen_legs(e, legs)[0]
    # the first leg of the route fails at its only step: it is unusable, and the agent is
    # still at the origin, so the whole trip is replanned from there without that leg
    e.hook("report", [("Reported", dict(goal=f"trip{''.join(_subgoals(e, legs))}", action="go", ok=False))])
    assert slots(e, "Unavailable", script=f"leg{first}")
    assert slots(e, "Epoch", root="trip")[0]["n"] == 2
    best = dijkstra(legs, 0, target, banned={first})
    [cost] = slots(e, "Cost", root="trip", epoch=2, cond=f"at n{target}")
    assert cost["cost"] == best
    chain = chosen_legs(e, legs)
    assert first not in chain
    assert check_chain(chain, legs, 0, target) == best
    assert not slots(e, "Plan", epoch=1) and not slots(e, "Cost", epoch=1)


def _subgoals(engine, legs):
    """The id suffix of the innermost goal of the current plan tree (where the first leg runs)."""
    suffix, goal = [], "trip"
    while True:
        [plan] = slots(engine, "Plan", goal=goal)
        a = legs[int(plan["script"].removeprefix("leg"))][0]
        sub = f"{goal}/at n{a}"
        if not slots(engine, "Goal", id=sub):
            return suffix
        suffix.append(f"/at n{a}")
        goal = sub


def test_unreachable_target_is_reported(program):
    legs = [(0, 1, 10), (1, 2, 10)]
    e = planner(program, legs, 0, 3)
    assert slots(e, "NoPlan", goal="trip")
    assert not slots(e, "Plan")
