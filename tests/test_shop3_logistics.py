# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""SHOP3's logistics domain (examples/logistic/logistic.lisp) in the port, against SHOP3 4.3.1's own runs: the
plan, its cost, and SHOP3's expansion count.

- 10 generated problems (2 to 8 cities, host/logistics_gen.py): oracle/logistics-4.3.1.txt.
- SHOP3's own Log_ran_problems_15 (15 packages, all ten problems, read from a clone at
  /home/user/shop-planner/shop3, only with SHOP3_FULL=1, 14 to 50 s each).
- dup2-1 (oracle/cases.lisp) is in tests/test_shop3_stage2.py: SHOP3 finds a task by its text.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "examples", "shop3", "host"))
from cases import (LOGISTICS_DIR, LOGISTICS_JSON, LOGISTICS_ORACLE, fmt_plan,  # noqa: E402
                   logistics_problem, oracle, shop3_logistics_problems)
from shop3_host import expansions, load, plan  # noqa: E402

PROBLEMS = {p["name"]: p for p in json.load(open(LOGISTICS_JSON))}
WANT = oracle(LOGISTICS_ORACLE)
FULL = bool(os.environ.get("SHOP3_FULL")) and os.path.exists(LOGISTICS_DIR)


@pytest.fixture(scope="module")
def prog():
    return load()


def run(prog, name, problem, root):
    tasks, init = logistics_problem(problem)
    r = plan(prog, "logistics", tasks, init, mode="first", root=root)
    return r, [(c, fmt_plan(p)) for c, p in zip(r["costs"], r["plans"])], WANT[(name, "first")]


@pytest.mark.parametrize("name", sorted(PROBLEMS, key=lambda n: tuple(int(x) for x in n[3:].split("_"))))
def test_generated_logistics_matches_shop3(prog, name):
    r, got, want = run(prog, name, PROBLEMS[name], "ordered")
    assert r["status"] == "solved"
    assert got == want["plans"]
    assert expansions(r) == want["expansions"]


@pytest.mark.skipif(not FULL, reason="set SHOP3_FULL=1 and clone shop-planner/shop3 to /home/user/shop-planner/shop3")
@pytest.mark.parametrize("k", [str(i) for i in range(1, 11)])
def test_shop3s_own_15_package_problems(prog, k):
    name = f"log-ran-15-{k}"
    r, got, want = run(prog, name, shop3_logistics_problems(15)[name], "unordered")
    assert got == want["plans"]
    assert expansions(r) == want["expansions"]
