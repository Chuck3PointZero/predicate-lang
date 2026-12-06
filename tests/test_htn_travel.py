# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The HTN travel planner (examples/htn_travel) against an independent shortest-path search.

The oracle here is a Dijkstra search over the explicit world graph (place, money, day pass, passport),
written from the list of legs and not from the task library the generator builds, so it also checks
that the library means what it should: that a leg is taken from where you are, that fares are paid and
passes make rides free, that a flight needs the passport, and that the passport and pass can be got only
where and when they can. The planner must agree on the cost and on the most money left at that cost.
The generic HTN oracle and plan replay (tests/htn_oracle.py) check the same plans from the other side.
"""
import filecmp
import os
import random
import sys

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "examples", "htn_travel", "tools"))

import make_domain as M  # noqa: E402
from htn_oracle import Library, check_goal, library_from_engine, rows, solve  # noqa: E402
from travel_oracle import MODES, best_trip, random_case, random_spec  # noqa: E402,F401


@pytest.fixture(scope="module")
def program():
    path, _diags, proj = build(os.path.join(ROOT, "examples", "htn_travel"))
    return load_program(path, proj.root)


def plan_for(program, spec, dest, money, e=None):
    e = e or Engine(program)
    e.assert_fact("Goal", dict(id=f"g{money}", tasks=[f"trip_to_{dest}"], state=[f"at:{spec['home']}"], money=money))
    e.run(20_000_000)
    return e, rows(e, "Plan", goal=f"g{money}")


# ---- the demo network ----------------------------------------------------------------------

BOUNDARIES = [0, 1, 24, 25, 26, 27, 28, 29, 30, 60, 100, 101, 102, 103, 104, 105, 106, 120, 200, 400]


@pytest.mark.parametrize("money", BOUNDARIES)
def test_the_demo_trip_matches_dijkstra_at_every_budget(program, money):
    e, plan = plan_for(program, M.DEMO, "CITY", money)
    truth = best_trip(M.DEMO, "CITY", money)
    assert truth is not None and len(plan) == 1
    assert (plan[0]["cost"], plan[0]["money"]) == truth


def test_the_demo_cascade_is_the_one_in_the_readme(program):
    got = {m: plan_for(program, M.DEMO, "CITY", m)[1][0]["cost"] for m in (0, 25, 26, 28, 29, 101, 102, 104, 105, 300)}
    assert got == {0: 300, 25: 300, 26: 162, 28: 162, 29: 158, 101: 158, 102: 145, 104: 145, 105: 143, 300: 143}


@pytest.mark.parametrize("money", [0, 26, 29, 102, 105, 300])
def test_the_demo_plans_replay(program, money):
    lib = library_from_engine(Engine(program))
    goal = {"g": (["trip_to_CITY"], {"at:HOME"}, money)}
    check_goal(solve(program, lib, goal), lib, "g", *goal["g"])


# ---- random networks -----------------------------------------------------------------------

def library_of(spec):
    ops, methods = M.library(spec)
    return Library({o["name"]: dict(cost=o["cost"], pre=o.get("pre", []), add=o.get("add", []),
                                    **{"del": o.get("del", [])}, pay=o.get("pay", 0), earn=o.get("earn", 0))
                    for o in ops},
                   {m["id"]: dict(task=m["task"], cost=m.get("cost", 0), pre=m.get("pre", []), subs=m["subs"])
                    for m in methods})


@pytest.mark.parametrize("seed", range(14))
def test_random_networks_match_dijkstra_and_replay(program, seed):
    spec, _places, goals = random_case(seed)
    lib = library_of(spec)
    e = solve(program, lib, goals)
    for gid, (tasks, state, money) in goals.items():
        truth = best_trip(spec, tasks[0].removeprefix("trip_to_"), money)
        plan = rows(e, "Plan", goal=gid)
        if truth is None:
            assert not plan
        else:
            assert (plan[0]["cost"], plan[0]["money"]) == truth
        check_goal(e, lib, gid, tasks, state, money)


def test_the_random_networks_exercise_the_features():
    """Over the very cases the test above runs, the passport and the day pass must each change the best
    trip somewhere, and so must the budget, or agreement with Dijkstra proves little."""
    passport_matters = pass_matters = budget_matters = 0
    for seed in range(14):
        spec, _places, goals = random_case(seed)
        for tasks, _state, money in goals.values():
            dest = tasks[0].removeprefix("trip_to_")
            full = best_trip(spec, dest, money)
            passport_matters += full != best_trip(spec, dest, money, passport_ok=False)
            pass_matters += full != best_trip(spec, dest, money, pass_ok=False)
            budget_matters += full != best_trip(spec, dest, money + 200)
    assert passport_matters >= 2 and pass_matters >= 2 and budget_matters >= 5, \
        (passport_matters, pass_matters, budget_matters)


# ---- the generated library and the shared rules ------------------------------------------------

def test_the_committed_domain_is_what_the_generator_writes():
    path = os.path.join(ROOT, "examples", "htn_travel", "domain", "trip.pred")
    assert open(path).read() == M.render(M.DEMO), "re-run tools/make_domain.py"


@pytest.mark.parametrize("rel", ["rules/vocab.pred", "rules/htn.pred"])
def test_the_rules_are_the_stateful_planners(rel):
    shared = os.path.join(ROOT, "examples", "htn_state", rel)
    copy = os.path.join(ROOT, "examples", "htn_travel", rel)
    assert filecmp.cmp(shared, copy, shallow=False), f"{rel} has drifted from examples/htn_state"


def test_two_legs_with_the_same_name_are_refused():
    spec = dict(home="A", legs=[dict(frm="A", to="B", mode="bus", minutes=5, fare=1),
                                dict(frm="A", to="B", mode="bus", minutes=9, fare=1)])
    with pytest.raises(ValueError, match="bus_A_B"):
        M.library(spec)
