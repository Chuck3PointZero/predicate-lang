# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Shared oracle and random-network generator for the travel planners (htn_travel, htn_params).

`best_trip` is a Dijkstra over the explicit world graph (place, money, day pass, passport), written from
the list of legs and not from any generated task library, so it checks what a library means as well as
what a planner does with it.
"""
import heapq
import random

import make_domain as M

def best_trip(spec, dest, money, passport_ok=True, pass_ok=True):
    """(minutes, most money left at that many minutes) to get from home to `dest`, or None.

    A trip is its preparations, then the travelling: first, at home, any affordable subset of {passport,
    day pass}; then only legs. That is the structure the library gives a trip, so it is what the oracle
    models; buying a pass in the middle of a journey is a different (and more flexible) problem."""
    legs = spec["legs"]
    starts = []
    for passport in (False, True) if passport_ok else (False,):
        for day_pass in (False, True) if pass_ok else (False,):
            spend = (M.PASSPORT["pay"] if passport else 0) + (M.PASS["pay"] if day_pass else 0)
            minutes = (M.PASSPORT["cost"] if passport else 0) + (M.PASS["cost"] if day_pass else 0)
            if spend <= money:
                starts.append((minutes, (spec["home"], money - spend, day_pass, passport)))
    best = {s: t for t, s in starts}
    heap = list(starts)
    heapq.heapify(heap)
    arrived = None
    while heap:
        t, state = heapq.heappop(heap)
        if t > best.get(state, float("inf")):
            continue
        place, m, has_pass, has_passport = state
        if place == dest:
            arrived = t if arrived is None else min(arrived, t)
        if arrived is not None and t > arrived:
            break
        for leg in legs:
            if leg["frm"] != place or (leg.get("passport") and not has_passport):
                continue
            fare = 0 if (has_pass and leg.get("pass_ok")) else leg["fare"]
            if m >= fare:
                nxt = (leg["to"], m - fare, has_pass, has_passport)
                if t + leg["minutes"] < best.get(nxt, float("inf")):
                    best[nxt] = t + leg["minutes"]
                    heapq.heappush(heap, (t + leg["minutes"], nxt))
    if arrived is None:
        return None
    return arrived, max(s[1] for s, t in best.items() if s[0] == dest and t == arrived)



MODES = {                       # mode: (minutes, fare, extra)
    "foot": ((60, 150), (0, 0), {}),
    "bus": ((10, 50), (4, 12), {"pass_ok": True}),
    "train": ((10, 50), (5, 14), {"pass_ok": True}),
    "taxi": ((5, 25), (25, 60), {}),
    "flight": ((8, 30), (40, 90), {"passport": True}),
}


def random_spec(rnd, n_places):
    places = ["HOME"] + [f"P{i}" for i in range(1, n_places)]
    legs = []
    for i in range(1, n_places):                              # a spine, so everything is reachable somehow
        a = rnd.choice(places[:i])
        legs.append(dict(frm=a, to=places[i], mode="foot", minutes=rnd.randint(40, 90), fare=0))
    for _ in range(rnd.randint(n_places, 2 * n_places)):
        a, b = rnd.sample(places, 2)
        mode = rnd.choice(list(MODES))
        if any((l["frm"], l["to"], l["mode"]) == (a, b, mode) for l in legs):
            continue                                          # one leg per mode between two places
        (m0, m1), (f0, f1), extra = MODES[mode]
        legs.append(dict(frm=a, to=b, mode=mode, minutes=rnd.randint(m0, m1), fare=rnd.randint(f0, f1), **extra))
    return dict(home="HOME", legs=legs), places


def random_case(seed):
    """A random network and three trips on it: (spec, places, {goal id: (tasks, start world, money)})."""
    rnd = random.Random(seed)
    spec, places = random_spec(rnd, rnd.randint(4, 6))
    goals = {}
    for k in range(3):
        dest = rnd.choice(places[1:])
        goals[f"g{k}"] = ([f"trip_to_{dest}"], {f"at:{spec['home']}"}, rnd.choice([0, 15, 40, 75, 120]))
    return spec, places, goals


