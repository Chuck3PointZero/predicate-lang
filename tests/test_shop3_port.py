# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The SHOP3 port (examples/shop3) against results recorded in SHOP3's own repository.

Oracle: a real run of SHOP3 4.3.1 (commit ce53f9b, SBCL 2.2.9), stored in
examples/shop3/oracle/. It agrees with these SHOP3-repo files:
- examples/toy/basic-example.txt: plan ((!DROP BANJO) (!PICKUP KIWI)), cost 2.0, 4 expansions.
- tests/sort-by-tests.lisp, tests/plan-num-limit-tests.lisp: :sort-by order, :all, :plan-num-limit.
- examples/axiom-else-bug.lisp, tests/misc.lisp: axiom branches and backtracking past them.
Not covered by any oracle, so not tested here: :unordered, :immediate, protections, :optimize-cost.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "examples", "shop3", "host"))
from shop3_host import atom, expansions, load, plan, task  # noqa: E402

ALTS = [atom("alt", "a", 1), atom("alt", "b", 2), atom("alt", "c", 3)]


@pytest.fixture(scope="module")
def prog():
    return load()


def choices(r):
    return [[step[1][0] for step in p] for p in r["plans"]]


def test_basic_example_matches_recorded_run(prog):
    r = plan(prog, "basic", [task("swap", "banjo", "kiwi")], [atom("have", "banjo")])
    assert r["status"] == "solved"
    assert r["plans"] == [[("!drop", ["banjo"], []), ("!pickup", ["kiwi"], [])]]
    assert r["costs"] == [2.0]
    assert expansions(r) == 4
    assert r["world"] == [("have", ("kiwi",), None)]


@pytest.mark.parametrize("domain,first", [("sort_by", "a"), ("sort_by_highest", "c")])
def test_sort_by_first_plan(prog, domain, first):
    r = plan(prog, domain, [task("sorting")], ALTS)
    assert choices(r) == [[first]]


@pytest.mark.parametrize("limit,want", [(1, ["a"]), (2, ["a", "b"]), (5, ["a", "b", "c"])])
def test_plan_num_limit(prog, limit, want):
    r = plan(prog, "sort_by", [task("sorting")], ALTS, limit=limit)
    assert [c[0] for c in choices(r)] == want


def test_all_plans_in_sorted_order(prog):
    assert [c[0] for c in choices(plan(prog, "sort_by", [task("sorting")], ALTS, mode="all"))] == ["a", "b", "c"]
    assert [c[0] for c in choices(plan(prog, "sort_by_highest", [task("sorting")], ALTS, mode="all"))] == ["c", "b", "a"]


def test_undo_restores_the_world_between_plans(prog):
    """After :all backtracks out of every plan, the world is the initial one."""
    r = plan(prog, "sort_by", [task("sorting")], ALTS, mode="all")
    assert r["world"] == sorted((p, tuple(a), v) for p, a, v in ALTS)


@pytest.mark.parametrize("name", ["simple-test", "test"])
def test_axiom_branches(prog, name):
    r = plan(prog, "axiom_else", [task(name)], [])
    assert r["plans"] == [[("!operator", [], [])]] and r["costs"] == [1.0]
    assert not r["engine"].facts("Reached")


def test_backtrack_domain(prog):
    task_ = task("example-with-backtrack", 2)
    r = plan(prog, "backtrack", [task_], [atom("bar", 22)])
    assert r["status"] == "solved" and r["plans"] == [[]]
    r = plan(prog, "backtrack", [task_], [])
    assert r["status"] == "failed" and r["plans"] == []
    assert not r["engine"].facts("Reached")
