# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The job-shop machine agents (examples/jobshop): the independent oracles, schedules
checked from scratch, agreement with the exact optimum, and the same decisions whichever
agent owns which machine (outside the token race)."""
import itertools
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "examples", "jobshop", "host")
sys.path.insert(0, HOST)

import jobshop_run  # noqa: E402
import jobshop_tools as T  # noqa: E402


# ---- the oracles themselves -----------------------------------------------------------

def test_ft06_optimum_is_55():
    assert T.optimum(T.FT06, time_limit=60) == (55, True)


def brute_force(inst):
    ops = {mc: [o for o in range(inst.n * inst.m) if inst.machine(o) == mc] for mc in range(inst.m)}
    best = None
    for combo in itertools.product(*[list(itertools.permutations(ops[mc])) for mc in range(inst.m)]):
        try:
            _, c = T.evaluate(inst, {mc: list(combo[mc]) for mc in range(inst.m)})
        except T.InvalidSchedule:
            continue
        best = c if best is None else min(best, c)
    return best


@pytest.mark.parametrize("n,m,seed", [(3, 3, 100), (3, 2, 101), (2, 4, 102), (4, 3, 103)])
def test_branch_and_bound_matches_brute_force(n, m, seed):
    inst = T.random_instance(n, m, seed, high=9)
    assert T.optimum(inst)[0] == brute_force(inst)


def test_checker_rejects_bad_schedules():
    inst = T.parse_orlib("two", "2 2\n0 3 1 2\n1 4 0 1\n")     # ops 0,1 = job 0; 2,3 = job 1
    assert T.check(inst, [[0, 3], [2, 1]], 6) == 6
    with pytest.raises(T.InvalidSchedule):
        T.check(inst, [[0, 3], [2, 1]], 5)                      # wrong makespan claimed
    with pytest.raises(T.InvalidSchedule):
        T.evaluate(inst, [[3, 0], [1, 2]])                      # a cycle
    with pytest.raises(T.InvalidSchedule):
        T.evaluate(inst, [[0], [2, 1]])                         # not a permutation


def test_orlib_round_trip():
    inst = T.random_instance(5, 4, 7)
    assert T.parse_orlib(inst.name, T.to_orlib(inst)).jobs == inst.jobs


# ---- the agents -----------------------------------------------------------------------

def run(inst, config, **kw):
    r, rep = jobshop_run.solve(inst, config, **kw)
    assert rep["status"] == "answered", rep
    assert rep["checked"], rep.get("check_error")
    assert rep["lb_valid"]
    return r, rep


def test_shifting_bottleneck_on_ft06():
    # the same numbers as a plain Python Shifting Bottleneck with Schrage's rule
    assert run(T.FT06, "team-plain")[1]["makespan"] == 60
    _r, rep = run(T.FT06, "team-sb")
    assert rep["makespan"] == 58 and rep["lb"] == 52 and rep["lb"] <= 55


def test_token_race_improves_to_a_local_optimum():
    inst = T.random_instance(6, 6, 1)
    _r, rep = run(inst, "team-descent")
    assert (rep["constructed"], rep["makespan"]) == (676, 636)
    assert rep["moves"] >= 1


@pytest.mark.parametrize("n,m,seed", [(4, 4, 1), (5, 4, 2)])
def test_team_reaches_the_optimum(n, m, seed):
    inst = T.random_instance(n, m, seed)
    opt, proved = T.optimum(inst, time_limit=30)
    assert proved
    _r, rep = run(inst, "team", patience=100)
    assert rep["makespan"] == opt


def test_stops_at_the_lower_bound():
    inst = T.random_instance(6, 4, 4)
    _r, rep = run(inst, "team", patience=100)
    assert rep["makespan"] == rep["lb"] == T.optimum(inst, time_limit=30)[0]
    assert rep["tabu_iterations"] < 100                         # stopped early: proved optimal


def test_ownership_does_not_change_the_decisions():
    # construction and the auction decide in the coordinator, after every report is in; only
    # the token race depends on arrival order (here no two machines race: lost_races == 0)
    inst = T.random_instance(5, 4, 2)
    team, a = run(inst, "team", patience=60)
    solo, b = run(inst, "solo", patience=60)
    assert a["lost_races"] == b["lost_races"] == 0
    assert a["makespan"] == b["makespan"] and a["tabu_iterations"] == b["tabu_iterations"]
    assert team.agents[0].answer["sequences"] == solo.agents[0].answer["sequences"]
    assert len(team.agents) == 1 + inst.m and len(solo.agents) == 2
