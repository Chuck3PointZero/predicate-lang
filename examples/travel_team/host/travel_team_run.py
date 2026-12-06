"""Run the travel team: a planner agent and a pool of worker agents coordinating through Linda.

Each agent is its own .pred engine (../planner, ../worker). The Linda space is the .pred
program in linda/space, in-process. As in the job-shop and QBF runners, everything is stepped in
a fixed round-robin order and the space's clock is logical, so a run is a function of its inputs:

    each round, each agent in turn: deliver its inbox (Replies), run its engine for at most
    `quantum` rule firings, submit the Ops it produced to the space in order.

The planner turns each trip's next step into a ("task", ...) tuple; workers take tasks, "do"
them (some steps are configured to fail), and put ("result", ...) tuples back; the planner takes
results and advances, or replans when a step failed. The run is checked by `trip_report`, which
looks only at what the workers actually executed and at the network, never at the planner's beliefs.

    python travel_team_run.py                       # the demo network, one traveller, no faults
    python travel_team_run.py --workers 3 --fail flight_aptE_aptW:fly
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from linda.server import Space, load_space_program  # noqa: E402
from linda.wire import to_fields  # noqa: E402
from predicate.compiler import build, load_program  # noqa: E402
from predicate.runtime.engine import Engine  # noqa: E402

PLANNER = os.path.join(HERE, "..", "planner")
WORKER = os.path.join(HERE, "..", "worker")
_PROGRAMS: dict[str, object] = {}


def program(path):
    path = os.path.abspath(path)
    if path not in _PROGRAMS:
        gen, _diags, proj = build(path)
        _PROGRAMS[path] = load_program(gen, proj.root)
    return _PROGRAMS[path]


class Agent:
    """One .pred engine and its mailbox."""

    def __init__(self, name, prog, facts):
        self.name = name
        self.engine = Engine(prog)
        for template, slots in facts:
            self.engine.assert_fact(template, slots)
        self.inbox: list[tuple[str, dict]] = []
        self.executed: list[dict] = []
        self.failed: list[tuple[str, str]] = []
        self.unfinished = False
        self.fired = 0

    def step(self, quantum):
        delivered, self.inbox = self.inbox, []
        for template, slots in delivered:
            self.engine.assert_fact(template, slots)
        res = self.engine.run(quantum, push_focus=not self.unfinished)
        self.unfinished = res.budget_hit
        ops = []
        for v in list(self.engine.step_outputs):
            if v.template == "Op":
                ops.append({"tag": v.tag, "op": v.op, "fields": [tuple(f) for f in v.fields],
                            "lease": v.lease, "existing": v.existing})
                self.engine.retract(v)
            elif v.template == "Executed":
                self.executed.append({"worker": v.worker, "goal": v.goal, "seq": v.seq, "epoch": v.epoch,
                                      "script": v.script, "action": v.action, "ok": v.ok})
                self.engine.retract(v)
            elif v.template == "Failed":
                self.failed.append((v.tag, v.status))
                self.engine.retract(v)
        self.fired += len(res.fired)
        return ops, res


class Team:
    """A planner, `workers` workers, and the trips they are to carry out.

    trips: [{"id": "ann_trip", "agent": "ann", "at": "HOME", "to": "CITY", "money": True}, ...]
    legs:  extra legs [(from, to, cost)] added to the planner's library (one step each), on top
           of the demo network in planner/scripts/network.pred
    flaky: [(script, action)]: steps every worker fails
    disruptions: [(round, script)]: at the start of that round a desk announces that the script
           is unavailable, by writing ("disruption", script) into the space
    delay_workers: workers are off duty for this many rounds, so tasks wait in the space
    """

    def __init__(self, trips, workers=2, legs=(), flaky=(), quantum=500, disruptions=(), delay_workers=0):
        self.space = Space(load_space_program(), clock=lambda: 0)
        self.quantum = quantum
        self.trips = trips
        self.legs = list(legs)
        facts = []
        for i, (a, b, c) in enumerate(self.legs):
            name = f"leg{i}"
            facts += [("Script", dict(name=name, cost=c, clears=f"at {a}")),
                      ("Needs", dict(script=name, cond=f"at {a}")),
                      ("Result", dict(script=name, cond=f"at {b}")),
                      ("Step", dict(script=name, seq=1, action="go", object=b))]
        for t in trips:
            facts.append(("Holds", dict(agent=t["agent"], cond=f"at {t['at']}")))
            if t.get("money"):
                facts.append(("Holds", dict(agent=t["agent"], cond="has money")))
            facts.append(("Goal", dict(id=t["id"], agent=t["agent"], cond=f"at {t['to']}")))
        self.planner = Agent("planner", program(PLANNER), facts)
        self.workers = [Agent(f"w{i}", program(WORKER),
                              [("Me", dict(name=f"w{i}"))] + [("Flaky", dict(script=s, action=a)) for s, a in flaky])
                        for i in range(workers)]
        self.agents = [self.planner] + self.workers
        self.rids = Counter()
        self.ops = Counter()
        self.rounds = 0
        self.disruptions = sorted(disruptions)
        self.delay_workers = delay_workers
        self.log: list[dict] = []       # every executed step, in the order the host saw it
        self._seen = {a.name: 0 for a in self.agents}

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
        """Hand every notification the space produced to its subscriber."""
        for a in self.agents:
            box = self.space.mailboxes.get(a.name)
            if box is None or not box.items:
                continue
            for p in box.take():
                a.inbox.append(("Event", {"sub": p["event"], "kind": p["kind"],
                                          "fields": to_fields(p["tuple"])[0], "seq": p["seq"]}))

    def announce(self):
        """Disruptions scheduled for this round: an ops desk writes them into the space."""
        while self.disruptions and self.disruptions[0][0] <= self.rounds:
            _, script = self.disruptions.pop(0)
            self.rids["desk"] += 1
            for s, payload in self.space.submit("desk", str(self.rids["desk"]), "out",
                                                fields=[("str", "disruption"), ("str", script)]):
                s(payload)
            self.ops["out"] += 1

    def resolved(self):
        """Every trip has either arrived or been found impossible."""
        done = {dict(f.slots)["goal"] for f in self.planner.engine.facts("Achieved")}
        done |= {dict(f.slots)["goal"] for f in self.planner.engine.facts("NoPlan")}
        return all(t["id"] in done for t in self.trips)

    def run(self, max_rounds=100_000):
        while self.rounds < max_rounds:
            self.rounds += 1
            progress = False
            self.announce()
            for a in self.agents:
                if a in self.workers and self.rounds <= self.delay_workers:
                    continue
                ops, res = a.step(self.quantum)
                for op in ops:
                    self.submit(a, op)
                self.notify()
                self.log += a.executed[self._seen[a.name]:]
                self._seen[a.name] = len(a.executed)
                progress = progress or bool(res.fired) or bool(ops)
                if a.failed:
                    return "failed"
            if self.resolved():
                return "resolved"
            if not progress and not any(a.inbox for a in self.agents) and self.rounds > self.delay_workers:
                return "stalled"
        return "timeout"

    # ---- what the planner ended up believing (for the report) ----

    def planner_view(self, template, **where):
        rows = [dict(f.slots) for f in self.planner.engine.facts(template)]
        return [r for r in rows if all(r.get(k) == v for k, v in where.items())]

    def executed(self):
        """Every step any worker carried out, in the order the host saw them."""
        return self.log


# ---- the independent check ---------------------------------------------------------------

def library(team):
    """Script -> (origin, destination, cost, number of steps), from the planner's own facts."""
    out = {}
    for s in team.planner_view("Script"):
        name = s["name"]
        needs = team.planner_view("Needs", script=name)
        result = team.planner_view("Result", script=name)
        steps = team.planner_view("Step", script=name)
        if needs and result:
            out[name] = (needs[0]["cond"], result[0]["cond"], s["cost"], len(steps))
    return out


def trip_report(team, trip):
    """What the traveller actually did, reconstructed from the workers' records alone.

    A leg is completed when every step of it was executed successfully, in order, within one
    plan epoch. Only completed legs move the traveller. Returns the legs in order, the place the
    traveller ended up, and the cost actually incurred.
    """
    lib = library(team)
    place = f"at {trip['at']}"
    progress: dict[tuple, int] = {}
    legs, moves = [], []
    for e in team.executed():
        if not (e["goal"] == trip["id"] or e["goal"].startswith(trip["id"] + "/")) or not e["ok"]:
            continue
        key = (e["goal"], e["script"], e["epoch"])
        if e["seq"] != progress.get(key, 0) + 1:
            continue
        progress[key] = e["seq"]
        origin, dest, cost, nsteps = lib[e["script"]]
        if e["seq"] == nsteps:
            legs.append(e["script"])
            moves.append((origin, dest, cost))
    connected = True
    for origin, dest, _ in moves:
        if origin != place:
            connected = False
        place = dest
    return {"legs": legs, "ended_at": place, "cost": sum(c for _, _, c in moves),
            "connected": connected, "arrived": connected and place == f"at {trip['to']}"}


def summary(team, status):
    return {"status": status, "rounds": team.rounds, "ops": dict(team.ops),
            "fired": {a.name: a.fired for a in team.agents},
            "trips": {t["id"]: trip_report(team, t) for t in team.trips},
            "replans": {dict(f.slots)["root"]: dict(f.slots)["n"] - 1 for f in team.planner.engine.facts("Epoch")},
            "tuples_left": len(team.space.tuples())}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--money", action="store_true", help="the traveller has money (flights and taxis)")
    ap.add_argument("--fail", action="append", default=[], metavar="SCRIPT:ACTION",
                    help="workers fail this step; repeatable")
    ap.add_argument("--delay-workers", type=int, default=0, help="workers start after this many rounds")
    ap.add_argument("--disrupt", action="append", default=[], metavar="ROUND:SCRIPT",
                    help="announce at the start of ROUND that SCRIPT is unavailable; repeatable")
    a = ap.parse_args()
    flaky = [tuple(f.split(":", 1)) for f in a.fail]
    disruptions = [(int(r), s) for r, s in (d.split(":", 1) for d in a.disrupt)]
    team = Team([{"id": "trip", "agent": "ann", "at": "HOME", "to": "CITY", "money": a.money}],
                workers=a.workers, flaky=flaky, disruptions=disruptions, delay_workers=a.delay_workers)
    status = team.run()
    print(json.dumps(summary(team, status), indent=2))
    return 0 if status == "resolved" else 1


if __name__ == "__main__":
    sys.exit(main())
