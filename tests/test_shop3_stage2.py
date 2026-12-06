# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Stage 2 of the SHOP3 port (examples/shop3): unordered task lists, :immediate, protections,
binding order, empty method tails. Every case is compared with what SHOP3 4.3.1 itself printed
(examples/shop3/oracle/cases-4.3.1.txt, from oracle/run_cases.lisp): the plans, their order, their
cost, and the number of expansions SHOP3 reports."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "examples", "shop3", "host"))
from cases import CASES, fmt_plan, oracle  # noqa: E402
from shop3_host import expansions, load, plan  # noqa: E402

ORACLE = oracle()


@pytest.fixture(scope="module")
def prog():
    return load()


@pytest.mark.parametrize("mode", ["all", "first"])
@pytest.mark.parametrize("name", sorted(CASES))
def test_case_matches_shop3(prog, name, mode):
    domain, tasks, init, root = CASES[name]
    want = ORACLE[(name, mode)]
    assert want["error"] is None
    r = plan(prog, domain, tasks, init, mode=mode, root=root)
    got = [(c, fmt_plan(p)) for c, p in zip(r["costs"], r["plans"])]
    assert got == want["plans"]
    assert r["status"] == ("solved" if want["plans"] else "failed")
    assert expansions(r) == want["expansions"]
