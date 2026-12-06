# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""SHOP3's blocks world (domain blocks-normal, examples/blocks/block2.lisp) in the port, with goal lists
kept as nested terms, against SHOP3 4.3.1's own runs: the plan, its cost, and SHOP3's expansion count.

- 17 generated problems (3 to 30 blocks; host/blocks_gen.py): oracle/blocks-4.3.1.txt.
- SHOP3's bw_ran_100_1 (100 blocks, 326 steps, 1,448 expansions): read from a clone of SHOP3 at
  /home/user/shop-planner/shop3 and run only with SHOP3_FULL=1 (about 80 s).
"""
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "examples", "shop3", "host"))
from cases import BLOCKS_JSON, BLOCKS_ORACLE, blocks_problem, fmt_plan, oracle  # noqa: E402
from shop3_host import expansions, load, plan  # noqa: E402

PROBLEMS = {p["name"]: p for p in json.load(open(BLOCKS_JSON))}
ORACLE = oracle(BLOCKS_ORACLE)
CLONE_100 = "/home/user/shop-planner/shop3/shop3/examples/blocks/problem100.lisp"


@pytest.fixture(scope="module")
def prog():
    return load()


def check(prog, name, problem):
    tasks, init = blocks_problem(problem)
    want = ORACLE[(name, "first")]
    r = plan(prog, "blocks", tasks, init, mode="first")
    assert r["status"] == "solved"
    assert [(c, fmt_plan(p)) for c, p in zip(r["costs"], r["plans"])] == want["plans"]
    assert expansions(r) == want["expansions"]


@pytest.mark.parametrize("name", sorted(PROBLEMS, key=lambda n: int(n.split("_")[1])))
def test_blocks_matches_shop3(prog, name):
    check(prog, name, PROBLEMS[name])


@pytest.mark.skipif(not (os.environ.get("SHOP3_FULL") and os.path.exists(CLONE_100)),
                    reason="set SHOP3_FULL=1 and clone shop-planner/shop3 to /home/user/shop-planner/shop3")
def test_shop3s_own_100_block_problem(prog):
    text = open(CLONE_100).read()
    body = text[text.index("(make-problem"):]
    i = body.index("'((achieve-goals")
    atoms = lambda s: [a.split() for a in re.findall(r"\(([^()]+)\)", s)]  # noqa: E731
    state = atoms(body[:i].split("'(", 1)[1])
    goals = atoms(body[i:].split(";;---")[0].replace("(achieve-goals", ""))
    check(prog, "bw_ran_100_1", {"state": state, "goals": goals})
