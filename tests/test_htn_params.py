# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Task parameters (examples/htn_params): schemas with variables, grounded by rules from static facts.

The contract is that schemas written once ground to exactly the library the generator in htn_travel writes
out in full, and so plan identically. Both are checked: the grounded operators and methods are compared fact
for fact with the generator's (names mapped between the two spellings), on the demo network and on random
networks; and the plans are compared with the independent Dijkstra over the world graph that already checks
htn_travel, on the same random cases, with the plan replayed step by step.
"""
import filecmp
import os
import shutil
import sys

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "examples", "htn_travel", "tools"))

import make_domain as M  # noqa: E402
from htn_oracle import check_goal, library_from_engine, rows  # noqa: E402
from travel_oracle import best_trip, random_case  # noqa: E402

PROJECT = os.path.join(ROOT, "examples", "htn_params")


@pytest.fixture(scope="module")
def demo():
    path, _d, proj = build(PROJECT)
    return load_program(path, proj.root)


@pytest.fixture(scope="module")
def schemas_only(tmp_path_factory):
    """The same project without the demo network, so that a network can be supplied."""
    dst = tmp_path_factory.mktemp("htn_params")
    shutil.copytree(os.path.join(PROJECT, "rules"), dst / "rules")
    (dst / "domain").mkdir()
    shutil.copy(os.path.join(PROJECT, "domain", "schemas.pred"), dst / "domain" / "schemas.pred")
    shutil.copy(os.path.join(PROJECT, "predicate.toml"), dst / "predicate.toml")
    path, _d, proj = build(str(dst))
    return load_program(path, proj.root)


def static_facts(spec):
    """The network, as the static facts the schemas are matched against."""
    places = []
    for leg in spec["legs"]:
        for p in (leg["frm"], leg["to"]):
            if p not in places:
                places.append(p)
    if spec["home"] not in places:
        places.append(spec["home"])
    facts = [f"place:{p}" for p in places]
    for leg in spec["legs"]:
        kind = "passport" if leg.get("passport") else "passok" if leg.get("pass_ok") and leg["fare"] > 0 else "plain"
        facts.append(f"leg:{leg['mode']}:{leg['frm']}:{leg['to']}:{leg['minutes']}:{leg['fare']}:{kind}")
    return facts


def engine_for(program, spec):
    e = Engine(program)
    for f in static_facts(spec):
        e.assert_fact("Static", dict(fact=f))
    return e


# ---- the grounded library is the generated one --------------------------------------------------

def spelled_with_colons(spec, ops, methods):
    """The generator's library, with its names written the way the schemas write them."""
    rename = {M.PASSPORT["name"]: M.PASSPORT["name"], M.PASS["name"]: M.PASS["name"]}
    for leg in spec["legs"]:
        base = f"{leg['mode']}_{leg['frm']}_{leg['to']}"
        rename[base] = f"{leg['mode']}:{leg['frm']}:{leg['to']}"
        rename[base + "_pass"] = f"{leg['mode']}:{leg['frm']}:{leg['to']}:pass"
    places = {p for leg in spec["legs"] for p in (leg["frm"], leg["to"])} | {spec["home"]}
    for p in places:
        rename[f"reach_{p}"] = f"reach:{p}"
        rename[f"trip_to_{p}"] = f"trip:{p}"
    n = lambda x: rename[x]                                                  # noqa: E731
    o = {(n(x["name"]), x["cost"], tuple(x.get("pre", [])), tuple(x.get("add", [])), tuple(x.get("del", [])),
          x.get("pay", 0), x.get("earn", 0)) for x in ops}
    m = {(n(x["task"]), x.get("cost", 0), tuple(x.get("pre", [])), tuple(n(s) for s in x["subs"])) for x in methods}
    return o, m


def grounded(e):
    o = {(r["name"], r["cost"], tuple(r["pre"]), tuple(r["add"]), tuple(r["del"]), r["pay"], r["earn"])
         for r in rows(e, "Operator")}
    m = {(r["task"], r["cost"], tuple(r["pre"]), tuple(r["subs"])) for r in rows(e, "Method")}
    return o, m


def test_the_demo_schemas_ground_to_the_generated_library(demo):
    e = Engine(demo)
    e.run(5_000_000)
    assert grounded(e) == spelled_with_colons(M.DEMO, *M.library(M.DEMO))
    assert not rows(e, "BadSchema")


@pytest.mark.parametrize("seed", range(14))
def test_random_networks_ground_to_the_generated_library(schemas_only, seed):
    spec, _places, _goals = random_case(seed)
    e = engine_for(schemas_only, spec)
    e.run(5_000_000)
    assert grounded(e) == spelled_with_colons(spec, *M.library(spec))
    assert not rows(e, "BadSchema")


# ---- and so it plans the same ---------------------------------------------------------------

@pytest.mark.parametrize("money", [0, 25, 26, 28, 29, 60, 101, 102, 103, 104, 105, 106, 200, 400])
def test_the_demo_plans_match_dijkstra(demo, money):
    e = Engine(demo)
    e.assert_fact("Goal", dict(id="g", tasks=["trip:CITY"], state=["at:HOME"], money=money))
    e.run(5_000_000)
    [plan] = rows(e, "Plan", goal="g")
    assert (plan["cost"], plan["money"]) == best_trip(M.DEMO, "CITY", money)


@pytest.mark.parametrize("seed", range(14))
def test_random_networks_plan_like_dijkstra_and_replay(schemas_only, seed):
    spec, _places, goals = random_case(seed)
    e = engine_for(schemas_only, spec)
    todo = {}
    for gid, (tasks, state, money) in goals.items():
        dest = tasks[0].removeprefix("trip_to_")
        todo[gid] = ([f"trip:{dest}"], state, money, dest)
        e.assert_fact("Goal", dict(id=gid, tasks=todo[gid][0], state=sorted(state), money=money))
    e.run(20_000_000)
    lib = library_from_engine(e)
    for gid, (tasks, state, money, dest) in todo.items():
        truth = best_trip(spec, dest, money)
        plan = rows(e, "Plan", goal=gid)
        assert (plan[0]["cost"], plan[0]["money"]) == truth
        check_goal(e, lib, gid, tasks, state, money)


# ---- size, and the files ------------------------------------------------------------------------

def test_the_schemas_are_much_smaller_than_the_library_they_ground_to():
    ops, methods = M.library(M.DEMO)
    schemas = open(os.path.join(PROJECT, "domain", "schemas.pred")).read().splitlines()
    written = [l for l in schemas if l.strip() and not l.strip().startswith("##")]
    generated = M.render(M.DEMO).splitlines()
    assert len(written) < 45 and len(generated) > 100, (len(written), len(generated))


def test_grounding_scales_with_the_network_not_with_the_schemas(schemas_only):
    """A bigger network is more static facts, and the same schemas: methods grow as places times legs."""
    from random import Random
    from travel_oracle import random_spec
    spec, places = random_spec(Random(7), 12)
    e = engine_for(schemas_only, spec)
    e.run(20_000_000)
    ops, methods = grounded(e)
    assert (ops, methods) == spelled_with_colons(spec, *M.library(spec))
    assert len(methods) > 400


@pytest.mark.parametrize("rel", ["rules/vocab.pred", "rules/htn.pred"])
def test_the_search_rules_are_the_stateful_planners(rel):
    shared = os.path.join(ROOT, "examples", "htn_state", rel)
    assert filecmp.cmp(shared, os.path.join(PROJECT, rel), shallow=False), f"{rel} has drifted from examples/htn_state"
