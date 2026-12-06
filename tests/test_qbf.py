# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The QBF agent team (examples/qbf): oracles, correctness against brute force,
certificates, the space's one-writer rule, fault injection, deterministic replay, and
withdrawal of level-tagged tuples."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "examples", "qbf", "host")
sys.path.insert(0, HOST)

import qbf_run  # noqa: E402
import qbf_tools as T  # noqa: E402


# ---- the oracles themselves -----------------------------------------------------------

def test_brute_force_on_the_sanity_pair_and_crafted_families():
    true, false = T.sanity_pair()
    assert T.brute_force(true) and not T.brute_force(false)
    for n in (1, 2, 3):
        for fam in (T.kbkf, T.qparity, T.equality):
            assert not T.brute_force(fam(n)), fam.__name__
            assert T.brute_force(T.negate(fam(n))), fam.__name__


def test_qdimacs_round_trip():
    f = T.random_qbf([("a", 3), ("e", 4), ("a", 2), ("e", 3)], 20, seed=5)
    g = T.parse_qdimacs(T.to_qdimacs(f))
    assert (g.nvars, g.prefix, g.clauses) == (f.nvars, f.prefix, f.clauses)


def test_proof_checker_accepts_valid_and_rejects_invalid_proofs():
    true, false = T.sanity_pair()
    refutation = {"L1": ("clause", "", "m0|m1@2")}
    assert T.check_proof(false, refutation, "L1") == "FALSE"
    with pytest.raises(T.ProofError):          # same steps under ∀x ∃y: tautological resolvent
        T.check_proof(true, refutation, "L1")
    proof = {"K1": ("cube", "1", "model:1,-2"), "K2": ("cube", "", "model:-1,2|K1@1")}
    assert T.check_proof(true, proof, "K2") == "TRUE"
    with pytest.raises(T.ProofError):          # a "model" that misses a clause
        T.check_proof(true, {"K": ("cube", "", "model:1,2")}, "K")


# ---- the agents ------------------------------------------------------------------------

@pytest.mark.parametrize("config", sorted(qbf_run.CONFIGS))
def test_sanity_pair_in_every_configuration(config):
    true, false = T.sanity_pair()
    for f, want in ((true, "TRUE"), (false, "FALSE")):
        _r, rep = qbf_run.solve(f, config, timeout=60)
        assert rep["answer"] == want and rep["certificate_checked"], rep


SMALL = [([("a", 5), ("e", 8)], 24), ([("e", 6), ("a", 6)], 16),
         ([("e", 4), ("a", 4), ("e", 6)], 34), ([("a", 3), ("e", 5), ("a", 3), ("e", 5)], 28)]


@pytest.mark.parametrize("config", ["solo", "full"])
def test_small_random_instances_match_brute_force(config):
    for i, (blocks, m) in enumerate(SMALL):
        for seed in range(3):
            f = T.random_qbf(blocks, m, seed=100 * i + seed)
            _r, rep = qbf_run.solve(f, config, timeout=120)
            want = "TRUE" if T.brute_force(f) else "FALSE"
            assert rep["answer"] == want, (blocks, m, seed, rep)
            assert rep["certificate_checked"], rep
            assert rep["lemmas_rejected"] == 0


# ---- constraints -------------------------------------------------------------------------

class Impostor:
    """A host-side fake agent (not .pred), for fault injection: it sends the Ops it is
    given on its first step and then stays quiet."""

    def __init__(self, name, ops):
        self.name, self.ops = name, ops
        self.inbox, self.inlog, self.outlog = [], [], []
        self.failed, self.answer, self.traces = [], None, {}
        self.busy, self.fired = 0.0, 0
        self.replies = []

    def step(self, quantum):
        self.replies += [s for t, s in self.inbox if t == "Reply"]
        self.inbox = []
        ops, self.ops = self.ops, []

        class Res:
            fired = []
        return ops, Res()


def op(tag, kind, fields):
    return {"tag": tag, "op": kind, "fields": fields, "lease": 0, "existing": True}


def test_a_forged_lemma_is_rejected_and_never_used():
    """An agent publishes "the empty clause follows from m0": if anyone used it, the
    answer to a TRUE instance would come out FALSE."""
    f = T.random_qbf([("a", 4), ("e", 6)], 12, seed=3)
    assert T.brute_force(f)
    liar = Impostor("X", [op("claim", "claim", [("str", "lemma.X")]),
                          op("lemma", "out", [("str", "lemma.X"), ("str", "X"), ("int", "1"),
                                              ("str", "clause"), ("str", ""), ("str", "m0")])])
    r = qbf_run.Run(f, "full", timeout=60, extra_agents=[liar])
    rep = r.report(r.run())
    assert rep["answer"] == "TRUE" and rep["certificate_checked"]
    heads = [(t.fields[0][1], t.fields[2][1]) for t in r.space.engine.facts("Tuple") if len(t.fields) > 2]
    assert ("bad", "X:1") in heads and ("ok", "X:1") not in heads
    for s in ("P", "A"):
        assert not [c for c in r.by_name[s].engine.facts("Clause") if c.id == "X:1"]


def test_only_the_owner_may_write_a_tuple_type():
    """Once P has claimed lemma.P, the space refuses lemma.P tuples from anyone else."""
    f = T.random_qbf([("a", 3), ("e", 5)], 10, seed=1)
    impostor = Impostor("Y", [op("claim", "claim", [("str", "lemma.P")]),
                              op("forge", "out", [("str", "lemma.P"), ("str", "P"), ("int", "99"),
                                                  ("str", "clause"), ("str", ""), ("str", "m0")])])
    r = qbf_run.Run(f, "full", timeout=60, extra_agents=[impostor])
    rep = r.report(r.run())
    assert rep["answer"] == ("TRUE" if T.brute_force(f) else "FALSE")
    statuses = [rp["status"] for rp in impostor.replies]
    assert len(statuses) == 2 and all("belongs to P" in s for s in statuses), statuses
    assert "P:99" not in r.lemmas()


def test_same_tuple_log_in_same_tuples_out():
    f = T.random_qbf([("e", 4), ("a", 4), ("e", 6)], 34, seed=11)
    r1, rep1 = qbf_run.solve(f, "full", timeout=60)
    _r2, rep2 = qbf_run.solve(f, "full", timeout=60)
    assert rep1["log_sha256"] == rep2["log_sha256"]          # whole runs repeat exactly
    for name in ("P", "A", "K", "C"):                        # and each agent is a function of its inputs
        a = r1.by_name[name]
        b = qbf_run.Agent(name, a.facts)
        for delivered, ops in zip(a.inlog, a.outlog):
            b.inbox = list(delivered)
            assert b.step(r1.quantum)[0] == ops, name


def test_level_tagged_moves_are_withdrawn_on_backtrack():
    """At the end, the move tuples left in the space are exactly the moves of the levels
    each searcher still has: everything below a backtrack was taken back with `in`."""
    f = T.random_qbf([("a", 4), ("e", 5), ("a", 4), ("e", 7)], 35, seed=3)
    r, rep = qbf_run.solve(f, "pa+hints", timeout=120)
    assert rep["answer"]
    withdrawn = sum(1 for a in ("P", "A") for ops in r.by_name[a].outlog for o in ops
                    if o["op"] == "in" and o["fields"][0][1].startswith("move."))
    assert withdrawn > 0
    for name in ("P", "A"):
        live = sorted((m.level, m.v, m.val) for m in r.by_name[name].engine.facts("MyMove"))
        in_space = sorted((int(t.fields[1][1]), int(t.fields[2][1]), t.fields[3][1] == "true")
                          for t in r.space.engine.facts("Tuple") if t.fields[0][1] == f"move.{name}")
        assert in_space == live, name
