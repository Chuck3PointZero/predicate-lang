"""Benchmark: every configuration on a fixed set of instances, measured against the exact
optimum (where the branch and bound proves one in time) and the agents' own lower bound.

    python jobshop_bench.py [--out ../results]      # writes results.json and results.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import jobshop_run  # noqa: E402
import jobshop_tools as T  # noqa: E402

INSTANCES = (["ft06"] + [f"rand-6x6-s{s}" for s in range(5)] + [f"rand-8x6-s{s}" for s in range(3)]
             + [f"rand-10x5-s{s}" for s in range(2)] + [f"rand-10x10-s{s}" for s in range(2)])
CONFIGS = ["team-plain", "team-sb", "team-descent", "team", "solo"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "results"))
    ap.add_argument("--optimum-limit", type=float, default=120)
    ap.add_argument("--patience", type=int, default=300)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rows = []
    for name in INSTANCES:
        inst = jobshop_run.load_instance(name)
        opt, proved = T.optimum(inst, time_limit=a.optimum_limit)
        for config in CONFIGS:
            _r, rep = jobshop_run.solve(inst, config, patience=a.patience)
            rep["optimum"], rep["optimum_proved"] = opt, proved
            rep["trivial_lb"] = T.trivial_lower_bound(inst)
            rows.append(rep)
            print(json.dumps({k: rep[k] for k in ("instance", "config", "status", "makespan", "lb",
                                                   "optimum", "optimum_proved", "checked", "parallel")}),
                  flush=True)
            with open(os.path.join(a.out, "results.json"), "w") as fh:
                json.dump(rows, fh, indent=1)
    with open(os.path.join(a.out, "results.md"), "w") as fh:
        fh.write(table(rows))


def table(rows):
    by = {(r["instance"], r["config"]): r for r in rows}
    names = list(dict.fromkeys(r["instance"] for r in rows))
    out = ["| Instance | LB (trivial / agents) | Optimum | " + " | ".join(CONFIGS) + " |",
           "|---|---|---|" + "---|" * len(CONFIGS)]
    for n in names:
        first = by[(n, CONFIGS[0])]
        opt = f"{first['optimum']}" + ("" if first["optimum_proved"] else " (best found)")
        cells = []
        for c in CONFIGS:
            r = by[(n, c)]
            ok = "" if r["checked"] else " ✗"
            cells.append(f"{r['makespan']}{ok}")
        out.append(f"| {n} | {first['trivial_lb']} / {first['lb']} | {opt} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    main()
