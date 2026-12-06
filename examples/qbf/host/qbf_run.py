"""Run the QBF agent team on one instance, deterministically.

The agents (../agents, one .pred engine each) and the Linda space (the .pred program in
linda/space, in-process) are stepped in a fixed round-robin order:

    each round, each agent in turn: deliver its inbox (Replies and Event notifications),
    run its engine for at most `quantum` rule firings, submit the Ops it produced to the
    space in order; then hand every notification the space produced to its subscriber.

Nothing else connects the agents. The space's clock is logical (always 0), so the same
inputs give the same tuples: the run is a function of the instance and the configuration.

    python qbf_run.py instance.qdimacs --config full [--timeout 600] [--json out.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
for p in (ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from linda.server import Space, load_space_program  # noqa: E402
from linda.wire import to_fields  # noqa: E402
from predicate.compiler import build, load_program  # noqa: E402
from predicate.runtime.engine import Engine  # noqa: E402
import qbf_tools  # noqa: E402

AGENTS = os.path.join(HERE, "..", "agents")

PERSONAS = {
    "S": {"own": "both", "epol": "strong", "apol": "strong"},   # the single-agent baseline
    "P": {"own": "e", "epol": "strong", "apol": "weak"},        # Prover: plays ∃ itself
    "A": {"own": "a", "epol": "weak", "apol": "strong"},        # Adversary: plays ∀ itself
}
PARTNER = {"P": "A", "A": "P"}
FEATURES = ("share_clauses", "share_cubes", "hints")
CONFIGS = {
    "solo":       (["S"], ()),
    "pa":         (["P", "A"], ()),
    "pa+clauses": (["P", "A"], ("share_clauses",)),
    "pa+cubes":   (["P", "A"], ("share_cubes",)),
    "pa+hints":   (["P", "A"], ("hints",)),
    "full":       (["P", "A"], FEATURES),
    # reference only, not a valid configuration: the searcher uses its own lemmas before
    # the Checker confirms them (measures what waiting for confirmation costs)
    "solo-trusted": (["S"], ("trust_own",)),
}

_PROGRAMS: dict[str, object] = {}


def program(path):
    path = os.path.abspath(path)
    if path not in _PROGRAMS:
        gen, _diags, proj = build(path)
        _PROGRAMS[path] = load_program(gen, proj.root)
    return _PROGRAMS[path]


class Agent:
    """One .pred engine and its mailbox. Records what it hears and says, for replay."""

    def __init__(self, name, facts, prog=None):
        self.name = name
        self.facts = facts
        self.engine = Engine(prog or program(AGENTS))
        for t, s in facts:
            self.engine.assert_fact(t, s)
        self.inbox: list[tuple[str, dict]] = []
        self.inlog: list[list] = []                 # per step: what was delivered
        self.outlog: list[list] = []                # per step: the Ops it produced
        self.traces: Counter = Counter()
        self.failed: list[str] = []
        self.answer = None
        self.busy = 0.0
        self.fired = 0
        self.unfinished = False                     # the last quantum ran out of budget

    def step(self, quantum):
        t0 = time.perf_counter()
        delivered, self.inbox = self.inbox, []
        for t, s in delivered:
            self.engine.assert_fact(t, s)
        # A run cut off by the budget leaves its modules on the focus stack; continue it
        # rather than pushing the whole sequence again (the stack would grow every step).
        res = self.engine.run(quantum, push_focus=not self.unfinished)
        self.unfinished = res.budget_hit
        ops = []
        for v in list(self.engine.step_outputs):
            if v.template == "Op":
                ops.append({"tag": v.tag, "op": v.op, "fields": [tuple(f) for f in v.fields],
                            "lease": v.lease, "existing": v.existing})
            elif v.template == "Trace":
                self.traces[(v.event, v.origin)] += 1
            elif v.template == "Failed":
                self.failed.append(v.what)
            elif v.template == "Answer":
                self.answer = {"value": v.value, "producer": v.producer, "lemma": v.lemma}
            self.engine.retract(v)
        self.inlog.append(delivered)
        self.outlog.append(ops)
        self.fired += len(res.fired)
        self.busy += time.perf_counter() - t0
        return ops, res


def searcher_facts(name, switches):
    facts = [("Role", {"name": "searcher"}), ("Me", {"name": name}), ("Persona", PERSONAS[name])]
    facts += [("Switch", {"name": s}) for s in switches]
    if name in PARTNER:
        facts.append(("Partner", {"name": PARTNER[name]}))
    return facts


def problem_facts(f: qbf_tools.QBF, searchers):
    block, quant = f.block_of(), f.quant_of()
    extra = len(f.prefix)                           # variables in no block: innermost, ∃
    qs = " ".join(quant.get(v, "e") for v in range(1, f.nvars + 1))
    bs = " ".join(str(block.get(v, extra)) for v in range(1, f.nvars + 1))
    facts = [("Role", {"name": "coordinator"}), ("Me", {"name": "C"}),
             ("Problem", {"nvars": f.nvars, "nclauses": len(f.clauses), "quants": qs, "blocks": bs})]
    facts += [("MClause", {"i": i, "lits": " ".join(map(str, c))}) for i, c in enumerate(f.clauses)]
    facts += [("Searcher", {"name": s}) for s in searchers]
    return facts


class Run:
    def __init__(self, f: qbf_tools.QBF, config="full", quantum=400, timeout=600.0,
                 searchers=None, switches=None, extra_agents=()):
        names, sw = CONFIGS[config]
        self.searchers = list(searchers or names)
        self.switches = tuple(sw if switches is None else switches)
        self.f, self.quantum, self.timeout = f, quantum, timeout
        self.space = Space(load_space_program(), clock=lambda: 0)
        self.agents = [Agent("C", problem_facts(f, self.searchers)),
                       Agent("K", [("Role", {"name": "checker"}), ("Me", {"name": "K"})]
                             + [("Peer", {"name": s}) for s in self.searchers + [a.name for a in extra_agents]])]
        self.agents += [Agent(s, searcher_facts(s, self.switches)) for s in self.searchers]
        self.agents += list(extra_agents)
        self.by_name = {a.name: a for a in self.agents}
        self.rids = Counter()
        self.log = hashlib.sha256()                 # every request the space saw, in order
        self.space_time = 0.0
        self.parallel_time = 0.0
        self.rounds = 0
        self.lemma_round: dict[str, int] = {}
        self.latency: list[int] = []
        self.ops_by_agent: Counter = Counter()

    # ------------------------------------------------------------------ plumbing
    def submit(self, agent, op):
        self.rids[agent.name] += 1
        rid = str(self.rids[agent.name])
        tag = op["tag"]

        def send(payload, agent=agent, tag=tag):
            agent.inbox.append(("Reply", {"tag": tag, "status": payload["status"],
                                          "fields": to_fields(payload.get("tuple", []))[0]}))

        self.log.update(json.dumps([agent.name, op["op"], op["fields"], op["lease"]]).encode())
        t0 = time.perf_counter()
        pairs = self.space.submit(agent.name, rid, op["op"], fields=op["fields"], send=send,
                                  lease=op["lease"], existing=op["existing"])
        for s, payload in pairs:
            s(payload)
        self.space_time += time.perf_counter() - t0
        self.ops_by_agent[agent.name] += 1
        head = op["fields"][0][1] if op["fields"] else ""
        if op["op"] == "out" and head.startswith("lemma."):
            self.lemma_round[f"{op['fields'][1][1]}:{op['fields'][2][1]}"] = self.rounds
        if op["op"] == "out" and head in ("ok", "bad"):
            lid = op["fields"][2][1]
            if lid in self.lemma_round:
                self.latency.append(self.rounds - self.lemma_round[lid])

    def notify(self):
        for a in self.agents:
            box = self.space.mailboxes.get(a.name)
            if box is None or not box.items:
                continue
            for p in box.take():
                a.inbox.append(("Event", {"sub": p["event"], "kind": p["kind"],
                                          "fields": to_fields(p["tuple"])[0], "seq": p["seq"]}))

    # ------------------------------------------------------------------ the loop
    def run(self):
        start = time.perf_counter()
        coordinator = self.by_name["C"]
        status = "unknown"
        while True:
            self.rounds += 1
            slowest = 0.0
            progress = False
            for a in self.agents:
                t0 = time.perf_counter()
                ops, res = a.step(self.quantum)
                for op in ops:
                    self.submit(a, op)
                self.notify()
                slowest = max(slowest, time.perf_counter() - t0)
                progress = progress or bool(res.fired) or bool(ops)
                if a.failed:
                    status = "failed"
            self.parallel_time += slowest
            if status == "failed":
                break
            if coordinator.answer:
                status = "answered"
                break
            if not progress and not any(a.inbox for a in self.agents):
                status = "stalled"
                break
            if time.perf_counter() - start > self.timeout:
                status = "timeout"
                break
        self.wall = time.perf_counter() - start
        return status

    # ------------------------------------------------------------------ results
    def lemmas(self):
        """All lemma tuples in the space: id -> (kind, lits, derivation)."""
        out = {}
        for t in self.space.engine.facts("Tuple"):
            f = t.fields
            if f and f[0][1].startswith("lemma.") and len(f) == 6:
                out[f"{f[1][1]}:{f[2][1]}"] = (f[3][1], f[4][1], f[5][1])
        return out

    def checker_counts(self):
        ok = bad = 0
        for t in self.space.engine.facts("Tuple"):
            h = t.fields[0][1] if t.fields else ""
            ok += h == "ok"
            bad += h == "bad"
        return ok, bad

    def report(self, status):
        ans = self.by_name["C"].answer
        rep = {"status": status, "answer": ans["value"] if ans else None,
               "producer": ans["producer"] if ans else None,
               "wall": round(self.wall, 3), "parallel": round(self.parallel_time, 3),
               "space_time": round(self.space_time, 3), "rounds": self.rounds,
               "searchers": self.searchers, "switches": list(self.switches),
               "failed": {a.name: a.failed for a in self.agents if a.failed},
               "log_sha256": self.log.hexdigest()}
        ok, bad = self.checker_counts()
        rep["lemmas_confirmed"], rep["lemmas_rejected"] = ok, bad
        rep["confirm_latency_rounds"] = (round(sum(self.latency) / len(self.latency), 2)
                                         if self.latency else None)
        per = {}
        for a in self.agents:
            tr = a.traces
            work = {k: sum(n for (e, o), n in tr.items() if e == k) for k in
                    ("conflict", "hit", "prop", "model", "decision", "lemma", "adopt")}
            work["foreign_conflict_hit_prop"] = sum(n for (e, o), n in tr.items()
                                                    if e in ("conflict", "hit", "prop") and o == "foreign")
            work["hint_decisions"] = tr.get(("decision", "hint"), 0)
            work["adopt_foreign"] = tr.get(("adopt", "foreign"), 0)
            per[a.name] = {"busy": round(a.busy, 3), "fired": a.fired, **work}
        rep["agents"] = per
        rep["certificate_checked"] = False
        if ans:
            try:
                value = qbf_tools.check_proof(self.f, self.lemmas(), ans["lemma"])
                rep["certificate_checked"] = value == ans["value"]
                if value != ans["value"]:
                    rep["certificate_error"] = f"proof shows {value}"
            except qbf_tools.ProofError as e:
                rep["certificate_error"] = str(e)
        return rep


def solve(f, config="full", **kw):
    r = Run(f, config, **kw)
    status = r.run()
    return r, r.report(status)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("instance")
    ap.add_argument("--config", default="full", choices=sorted(CONFIGS))
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--quantum", type=int, default=400)
    ap.add_argument("--json")
    ap.add_argument("--brute", action="store_true", help="also check against brute force (<= 20 vars)")
    a = ap.parse_args()
    with open(a.instance) as fh:
        f = qbf_tools.parse_qdimacs(fh.read())
    _r, rep = solve(f, a.config, quantum=a.quantum, timeout=a.timeout)
    rep["instance"] = os.path.basename(a.instance)
    rep["nvars"], rep["nclauses"] = f.nvars, len(f.clauses)
    if a.brute and f.nvars <= 20:
        rep["brute_force"] = "TRUE" if qbf_tools.brute_force(f) else "FALSE"
    out = json.dumps(rep, indent=1)
    if a.json:
        with open(a.json, "w") as fh:
            fh.write(out)
    print(out)


if __name__ == "__main__":
    main()
