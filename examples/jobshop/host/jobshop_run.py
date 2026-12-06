"""Run the job-shop agents on one instance, deterministically.

The agents (../agents, one .pred engine each) and the Linda space (the .pred program in
linda/space, in-process) are stepped in a fixed round-robin order, as in the QBF runner:

    each round, each agent in turn: deliver its inbox (Replies and Event notifications),
    run its engine for at most `quantum` rule firings, submit the Ops it produced to the
    space in order; then hand every notification the space produced to its subscriber.

The space's clock is logical (always 0), so a run is a function of the instance and the
configuration. The answer is checked by jobshop_tools, which shares no code with the agents.

    python jobshop_run.py ft06 --config team
    python jobshop_run.py rand-10x10-s0 --config team --optimum
    python jobshop_run.py path/to/instance.txt          # OR-Library format
"""
from __future__ import annotations

import argparse
import json
import os
import re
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
import jobshop_tools  # noqa: E402

AGENTS = os.path.join(HERE, "..", "agents")

# name -> (one agent per machine?, re-optimize?, token race?, tabu auction?)
CONFIGS = {
    "solo":         (False, True, True, True),     # one agent owns every machine: the baseline
    "team":         (True, True, True, True),      # one agent per machine
    "team-descent": (True, True, True, False),     # no tabu search: stops at a local optimum
    "team-sb":      (True, True, False, False),    # Shifting Bottleneck only, no improvement
    "team-plain":   (True, False, False, False),   # bottleneck commits only, no re-optimization
}
TENURE = 8

_PROGRAM = None


def program():
    global _PROGRAM
    if _PROGRAM is None:
        gen, _diags, proj = build(os.path.abspath(AGENTS))
        _PROGRAM = load_program(gen, proj.root)
    return _PROGRAM


class Agent:
    """One .pred engine and its mailbox."""

    def __init__(self, name, facts):
        self.name = name
        self.engine = Engine(program())
        for t, s in facts:
            self.engine.assert_fact(t, s)
        self.inbox: list[tuple[str, dict]] = []
        self.traces: Counter = Counter()
        self.failed: list[str] = []
        self.answer = None
        self.busy = 0.0
        self.fired = 0
        self.unfinished = False

    def step(self, quantum):
        t0 = time.perf_counter()
        delivered, self.inbox = self.inbox, []
        for t, s in delivered:
            self.engine.assert_fact(t, s)
        res = self.engine.run(quantum, push_focus=not self.unfinished)
        self.unfinished = res.budget_hit
        ops = []
        for v in list(self.engine.step_outputs):
            if v.template == "Op":
                ops.append({"tag": v.tag, "op": v.op, "fields": [tuple(f) for f in v.fields],
                            "lease": v.lease, "existing": v.existing})
            elif v.template == "Trace":
                self.traces[v.event] += 1
                if v.event in ("lb", "constructed", "descended"):
                    self.traces[v.event + "=" + v.detail] += 1
            elif v.template == "Failed":
                self.failed.append(v.what)
            elif v.template == "Answer":
                self.answer = {"makespan": v.makespan, "lb": v.lb, "version": v.version,
                               "rounds": v.rounds, "iterations": v.iterations,
                               "sequences": [[int(x) for x in s.split()] for s in v.schedule.split("|")]}
            self.engine.retract(v)
        self.fired += len(res.fired)
        self.busy += time.perf_counter() - t0
        return ops, res


def coordinator_facts(inst, reopt, descend, tabu, patience, max_iter):
    facts = [("Role", {"name": "coordinator"}), ("Me", {"name": "C"}),
             ("Problem", {"n": inst.n, "m": inst.m, "reopt": reopt, "descend": descend, "tabu": tabu,
                          "patience": patience, "max_iter": max_iter})]
    facts += [("JobLine", {"j": j, "ops": " ".join(f"{mc} {d}" for mc, d in job)})
              for j, job in enumerate(inst.jobs)]
    return facts


def machine_facts(name, machines):
    return ([("Role", {"name": "machine"}), ("Me", {"name": name}), ("Tenure", {"n": TENURE})]
            + [("Owns", {"machine": k}) for k in machines])


class Run:
    def __init__(self, inst, config="team", quantum=200, timeout=600.0, patience=200, max_iter=2000):
        per_machine, reopt, descend, tabu = CONFIGS[config]
        self.inst, self.config, self.quantum, self.timeout = inst, config, quantum, timeout
        self.space = Space(load_space_program(), clock=lambda: 0)
        self.agents = [Agent("C", coordinator_facts(inst, reopt, descend, tabu, patience, max_iter))]
        if per_machine:
            self.agents += [Agent(f"M{k}", machine_facts(f"M{k}", [k])) for k in range(inst.m)]
        else:
            self.agents.append(Agent("M", machine_facts("M", range(inst.m))))
        self.rids = Counter()
        self.ops = Counter()
        self.parallel_time = 0.0
        self.rounds = 0

    def submit(self, agent, op):
        self.rids[agent.name] += 1

        def send(payload, agent=agent, tag=op["tag"]):
            agent.inbox.append(("Reply", {"tag": tag, "status": payload["status"],
                                          "fields": to_fields(payload.get("tuple", []))[0]}))

        pairs = self.space.submit(agent.name, str(self.rids[agent.name]), op["op"], fields=op["fields"],
                                  send=send, lease=op["lease"], existing=op["existing"])
        for s, payload in pairs:
            s(payload)
        self.ops[op["op"]] += 1

    def notify(self):
        for a in self.agents:
            box = self.space.mailboxes.get(a.name)
            if box is None or not box.items:
                continue
            for p in box.take():
                a.inbox.append(("Event", {"sub": p["event"], "kind": p["kind"],
                                          "fields": to_fields(p["tuple"])[0], "seq": p["seq"]}))

    def run(self):
        start = time.perf_counter()
        coordinator = self.agents[0]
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

    def report(self, status):
        ans = self.agents[0].answer
        machines = self.agents[1:]
        total = Counter()
        for a in machines:
            total.update(a.traces)
        def traced(event):
            return next((int(k.split("=")[1]) for k in self.agents[0].traces
                         if k.startswith(event + "=")), None)

        rep = {"instance": self.inst.name, "n": self.inst.n, "m": self.inst.m, "config": self.config,
               "status": status, "makespan": ans["makespan"] if ans else None,
               "lb": ans["lb"] if ans else None,
               "constructed": traced("constructed"), "descended": traced("descended"),
               "tabu_iterations": ans["iterations"] if ans else None,
               "wall": round(self.wall, 3), "parallel": round(self.parallel_time, 3),
               "rounds": self.rounds, "versions": ans["version"] if ans else None,
               "solves": total["solve"], "reopts": total["reopt"],
               "moves": total["move"], "lost_races": total["lost"], "tabu_moves": total["tabu_move"],
               "ops": dict(self.ops),
               "failed": {a.name: a.failed for a in self.agents if a.failed}}
        rep["checked"] = False
        if ans:
            try:
                cmax = jobshop_tools.check(self.inst, ans["sequences"], ans["makespan"])
                rep["checked"] = True
                rep["lb_valid"] = ans["lb"] <= cmax
            except jobshop_tools.InvalidSchedule as e:
                rep["check_error"] = str(e)
        return rep


def solve(inst, config="team", **kw):
    r = Run(inst, config, **kw)
    status = r.run()
    return r, r.report(status)


def load_instance(spec):
    if spec == "ft06":
        return jobshop_tools.FT06
    m = re.fullmatch(r"rand-(\d+)x(\d+)-s(\d+)", spec)
    if m:
        return jobshop_tools.random_instance(int(m[1]), int(m[2]), int(m[3]))
    with open(spec) as fh:
        return jobshop_tools.parse_orlib(os.path.basename(spec), fh.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("instance", help="ft06, rand-NxM-sSEED, or an OR-Library file")
    ap.add_argument("--config", default="team", choices=sorted(CONFIGS))
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--quantum", type=int, default=200)
    ap.add_argument("--patience", type=int, default=200)
    ap.add_argument("--max-iter", type=int, default=2000)
    ap.add_argument("--optimum", action="store_true", help="also run the exact branch and bound")
    ap.add_argument("--json")
    a = ap.parse_args()
    inst = load_instance(a.instance)
    _r, rep = solve(inst, a.config, quantum=a.quantum, timeout=a.timeout, patience=a.patience,
                    max_iter=a.max_iter)
    if a.optimum:
        rep["optimum"], rep["optimum_proved"] = jobshop_tools.optimum(inst, time_limit=120)
    out = json.dumps(rep, indent=1)
    if a.json:
        with open(a.json, "w") as fh:
            fh.write(out)
    print(out)


if __name__ == "__main__":
    main()
