# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The stateful HTN planner (examples/htn_state) against an independent search and a replay check.

Oracle: an exhaustive search over (world, remaining tasks) written in plain Python, memoised, that
shares no code with the rules. For every goal the planner's cost must equal the oracle's. Replay:
the plan the planner reports (its trace of method and operator steps) is re-executed from the start
world with its own simple interpreter, which checks every step is legitimate: each method applied to
the task it belongs to, each precondition and the budget respected, and the cost and the final world
equal to what the planner reported.
"""
import os
import random
import sys

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from htn_oracle import (Library, check_goal, library_from_engine, oracle, replay, rows, solve,  # noqa: E402
                        trace_steps)

FACTS = ["f0", "f1", "f2", "f3", "f4"]


@pytest.fixture(scope="module")
def program():
    path, _diags, proj = build(os.path.join(ROOT, "examples", "htn_state"))
    return load_program(path, proj.root)


# ---- the shipped errands domain, read back from the engine's own facts --------------------------

@pytest.mark.parametrize("money", [0, 5, 14, 15, 20, 29, 35, 40, 45, 60, 100])
def test_errands_match_the_oracle_at_every_budget(program, money):
    boot = Engine(program)                                  # the library, as shipped in domain/
    lib = library_from_engine(boot)
    goal = {"day": (["errands"], {"at:HOME"}, money)}
    e = solve(program, lib, goal)
    check_goal(e, lib, "day", *goal["day"])


@pytest.mark.parametrize("start", ["at:HOME", "at:BANK", "at:SHOP", "at:POST"])
@pytest.mark.parametrize("tasks", [["go_POST"], ["shopping", "mailing"], ["get_money", "dinner"],
                                   ["mailing", "shopping", "dinner"]])
def test_errands_pieces_from_every_starting_place(program, start, tasks):
    lib = library_from_engine(Engine(program))
    state = {start, "food"} if "dinner" in tasks and "shopping" not in tasks else {start}
    goal = {"g": (tasks, state, 40)}
    check_goal(solve(program, lib, goal), lib, "g", *goal["g"])


def test_the_errands_plan_changes_with_the_budget(program):
    """More money buys speed: the cheapest plan can only get cheaper as the budget grows."""
    lib = library_from_engine(Engine(program))
    costs = [oracle(lib, {"at:HOME"}, m, ["errands"]) for m in (0, 20, 45, 100)]
    assert costs == sorted(costs, reverse=True) and costs[0] > costs[-1]


# ---- random domains ---------------------------------------------------------------------------

def random_library(rnd):
    ops = {}
    for i in range(rnd.randint(4, 7)):
        ops[f"o{i}"] = dict(cost=rnd.randint(1, 15),
                            pre=sorted(rnd.sample(FACTS, rnd.randint(0, 2))),
                            add=sorted(rnd.sample(FACTS, rnd.randint(0, 2))),
                            **{"del": sorted(rnd.sample(FACTS, rnd.randint(0, 1)))},
                            pay=rnd.choice([0, 0, 5, 10, 25]), earn=rnd.choice([0, 0, 0, 20]))
    methods, tasks = {}, [f"T{i}" for i in range(rnd.randint(3, 5))]
    for i, t in enumerate(tasks):
        lower = list(ops) + tasks[:i]                       # subtasks come from below: the library is acyclic
        for j in range(rnd.randint(1, 3)):
            methods[f"{t}.m{j}"] = dict(task=t, cost=rnd.randint(0, 3),
                                        pre=sorted(rnd.sample(FACTS, rnd.randint(0, 1))),
                                        subs=[rnd.choice(lower) for _ in range(rnd.randint(1, 3))])
    return Library(ops, methods), tasks


@pytest.mark.parametrize("seed", range(30))
def test_random_domains_match_the_oracle_and_replay(program, seed):
    rnd = random.Random(seed)
    lib, tasks = random_library(rnd)
    goals = {}
    for g in range(3):
        goals[f"g{g}"] = ([rnd.choice(tasks) for _ in range(rnd.randint(1, 2))],
                          set(rnd.sample(FACTS, rnd.randint(0, 3))), rnd.choice([0, 10, 30, 60]))
    e = solve(program, lib, goals)
    for gid, (ts, state, money) in goals.items():
        check_goal(e, lib, gid, ts, state, money)


def _case(seed):
    rnd = random.Random(seed)
    lib, tasks = random_library(rnd)
    goals = {}
    for g in range(3):
        goals[f"g{g}"] = ([rnd.choice(tasks) for _ in range(rnd.randint(1, 2))],
                          set(rnd.sample(FACTS, rnd.randint(0, 3))), rnd.choice([0, 10, 30, 60]))
    return lib, goals


@pytest.mark.parametrize("seed", [1016, 1031, 1156])
def test_an_operator_may_delete_and_add_the_same_fact(program, seed):
    """Seeds found by search. Each library has an operator that deletes and adds one fact; the fact must
    be there afterwards (the adds apply after the deletes), or plans through it are lost."""
    lib, goals = _case(seed)
    e = solve(program, lib, goals)
    for gid, (ts, state, money) in goals.items():
        check_goal(e, lib, gid, ts, state, money)


@pytest.mark.parametrize("seed", [2574, 3330])
def test_a_dominated_point_is_revived_when_a_cheaper_way_to_it_turns_up(program, seed):
    """Seeds found by search. A point with less money than another is dead only while it is also no
    cheaper; a later, cheaper way to it must bring it back, or the cheapest plan is lost."""
    lib, goals = _case(seed)
    e = solve(program, lib, goals)
    for gid, (ts, state, money) in goals.items():
        check_goal(e, lib, gid, ts, state, money)


def test_random_domains_are_not_all_trivial(program):
    """The generator must produce both solvable and unsolvable goals, and goals whose answer depends
    on the budget, or the test above proves little."""
    solvable = unsolvable = budget_sensitive = 0
    for seed in range(30):
        rnd = random.Random(seed)
        lib, tasks = random_library(rnd)
        for _ in range(3):
            ts = [rnd.choice(tasks) for _ in range(rnd.randint(1, 2))]
            state = set(rnd.sample(FACTS, rnd.randint(0, 3)))
            rnd.choice([0, 10, 30, 60])
            costs = {m: oracle(lib, state, m, ts) for m in (0, 10, 30, 60)}
            if any(c is not None for c in costs.values()):
                solvable += 1
            else:
                unsolvable += 1
            if len({c for c in costs.values()}) > 1:
                budget_sensitive += 1
    assert solvable > 10 and unsolvable > 10 and budget_sensitive > 5
