# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The travel team (examples/travel_team): a planner and a pool of workers coordinating through
a Linda space.

What happened is checked from the workers' own records and the network, not from the planner's
beliefs: the legs the traveller actually completed must form a connected chain from the origin,
and without faults the cost must equal Dijkstra's.
"""
import filecmp
import heapq
import os
import random
import sys
from collections import Counter

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "examples", "travel_team", "host")
sys.path.insert(0, HOST)

import travel_team_run as T  # noqa: E402

TRIP = {"id": "trip", "agent": "ann", "at": "HOME", "to": "CITY", "money": True}


def stray_tuples(team):
    """Tasks or results left in the space: work that was posted and never settled."""
    return [t for t in team.space.tuples() if t[0] in ("task", "result")]


def executions(team):
    return Counter((e["goal"], e["seq"], e["epoch"]) for e in team.executed())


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


# ---- one traveller on the demo network -----------------------------------------------------

def test_a_trip_is_carried_out_through_the_space():
    team = T.Team([TRIP], workers=2)
    assert team.run() == "resolved"
    r = T.trip_report(team, TRIP)
    assert r["legs"] == ["bus_home_stn", "train_stn_aptE", "flight_aptE_aptW", "train_aptW_city"]
    assert r["arrived"] and r["cost"] == 143
    # 13 steps in all, each written once, executed once, and answered once
    assert sum(executions(team).values()) == 13 and max(executions(team).values()) == 1
    assert team.ops["out"] == 26 and team.ops["claim"] == 1
    assert not stray_tuples(team)


def test_work_is_shared_between_workers():
    team = T.Team([TRIP], workers=3)
    assert team.run() == "resolved"
    assert all(w.executed for w in team.workers)
    assert sum(len(w.executed) for w in team.workers) == 13


def test_a_failed_step_replans_the_trip_through_the_space():
    team = T.Team([TRIP], workers=3, flaky=[("flight_aptE_aptW", "fly")])
    assert team.run() == "resolved"
    r = T.trip_report(team, TRIP)
    assert r["legs"] == ["bus_home_stn", "train_stn_aptE", "coach_aptE_city"]
    assert r["arrived"] and r["cost"] == 158
    assert team.planner_view("Epoch", root="trip")[0]["n"] == 2
    assert not stray_tuples(team)


def test_nobody_but_the_planner_can_write_tasks():
    team = T.Team([TRIP], workers=1)
    assert team.run() == "resolved"
    got = []
    pairs = team.space.submit("w0", "forged", "out", send=got.append,
                              fields=[("str", "task"), ("str", "x"), ("int", "1"), ("int", "1"),
                                      ("str", "s"), ("str", "a"), ("str", "o")])
    for send, payload in pairs:
        send(payload)
    [payload] = got
    assert payload["status"].startswith("error") and "planner" in payload["status"]


def test_an_unreachable_destination_is_reported_not_attempted():
    team = T.Team([{**TRIP, "to": "MARS"}], workers=1)
    assert team.run() == "resolved"
    assert team.planner_view("NoPlan", goal="trip")
    assert not team.executed() and not stray_tuples(team)


# ---- disruptions announced while the trip is under way ---------------------------------------

@pytest.mark.parametrize("at_round", range(1, 11))
def test_a_cancellation_at_any_moment_never_leaves_the_traveller_inconsistent(at_round):
    """Whenever the bus is cancelled, the legs actually completed form a connected chain that
    arrives; no step is carried out twice; nothing is left behind in the space."""
    team = T.Team([TRIP], workers=3, disruptions=[(at_round, "bus_home_stn")])
    assert team.run() == "resolved"
    r = T.trip_report(team, TRIP)
    assert r["connected"] and r["arrived"]
    assert r["cost"] in (143, 147)               # the bus if it was already under way, else the walk
    assert max(executions(team).values()) == 1
    assert not stray_tuples(team)


def test_a_task_nobody_has_taken_is_taken_back_with_inp():
    # the workers are off duty, so the bus task sits in the space when the bus is cancelled
    team = T.Team([TRIP], workers=2, disruptions=[(3, "bus_home_stn")], delay_workers=5)
    assert team.run() == "resolved"
    r = T.trip_report(team, TRIP)
    assert "bus_home_stn" not in r["legs"] and r["legs"][0] == "walk_home_stn"
    assert r["arrived"] and r["cost"] == 147
    assert team.ops["inp"] == 1
    assert not any(e["script"] == "bus_home_stn" for e in team.executed())
    assert not stray_tuples(team)


def test_a_leg_under_way_is_finished_and_the_trip_replans_afterwards():
    # the flight is cancelled while the traveller is still on the bus
    team = T.Team([TRIP], workers=3, disruptions=[(5, "flight_aptE_aptW")])
    assert team.run() == "resolved"
    r = T.trip_report(team, TRIP)
    assert r["legs"] == ["bus_home_stn", "train_stn_aptE", "coach_aptE_city"]
    assert r["arrived"] and r["cost"] == 158


# ---- many travellers, a worker pool, a larger network --------------------------------------

def network(n, outdeg, seed):
    rnd = random.Random(seed)
    legs = [(f"p{i}", f"p{(i + 1) % n}", rnd.randint(40, 60)) for i in range(n)]
    for a in range(n):
        for _ in range(outdeg - 1):
            b = rnd.randrange(n)
            if b != a:
                legs.append((f"p{a}", f"p{b}", rnd.randint(5, 60)))
    return legs


def trips_for(n, count, seed):
    rnd = random.Random(seed)
    return [{"id": f"t{i}", "agent": f"a{i}", "at": f"p{rnd.randrange(n)}", "to": f"p{rnd.randrange(n)}"}
            for i in range(count)]


@pytest.mark.parametrize("n,trips,workers,seed", [(15, 4, 2, 1), (30, 6, 3, 2)])
def test_many_travellers_share_a_worker_pool_and_all_arrive_optimally(n, trips, workers, seed):
    legs, tr = network(n, 4, seed), trips_for(n, trips, seed)
    tr = [t for t in tr if t["at"] != t["to"]]
    team = T.Team(tr, workers=workers, legs=legs)
    assert team.run() == "resolved"
    for t in tr:
        r = T.trip_report(team, t)
        assert r["arrived"], r
        assert r["cost"] == dijkstra(legs, t["at"], t["to"])
    assert max(executions(team).values()) == 1
    assert not stray_tuples(team)


def test_random_faults_never_strand_or_corrupt_a_trip():
    """Workers fail some legs. Every trip must still end consistently: arrived by a connected chain
    that avoids the failed legs, or reported impossible."""
    n, seed = 20, 7
    legs, tr = network(n, 4, seed), trips_for(n, 6, seed)
    tr = [t for t in tr if t["at"] != t["to"]]
    rnd = random.Random(seed)
    bad = sorted(rnd.sample(range(len(legs)), 6))
    team = T.Team(tr, workers=3, legs=legs, flaky=[(f"leg{i}", "go") for i in bad])
    assert team.run() == "resolved"
    failed = {f"leg{i}" for i in bad}
    for t in tr:
        r = T.trip_report(team, t)
        if team.planner_view("NoPlan", goal=t["id"]):
            continue
        assert r["arrived"], r
        assert not failed & set(r["legs"])
    assert not stray_tuples(team)


# ---- the planner copies the shared rules byte for byte -------------------------------------

@pytest.mark.parametrize("rel", ["rules/vocab.pred", "rules/plan.pred", "scripts/network.pred"])
def test_planner_rules_are_the_travel_planners(rel):
    """The team's planner reuses the travel planner's rules unchanged; only plan.link.pred is its own."""
    shared = os.path.join(ROOT, "examples", "travel_planner", rel)
    copy = os.path.join(ROOT, "examples", "travel_team", "planner", rel)
    assert filecmp.cmp(shared, copy, shallow=False), f"{rel} has drifted from examples/travel_planner"
