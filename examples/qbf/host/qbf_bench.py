"""Run instances × configurations, one subprocess each, with a time limit and a memory
cap. Results are appended to a JSONL file, so an interrupted sweep resumes where it
stopped.

    python qbf_bench.py results.jsonl --set small --configs solo,pa,full [--timeout 600]
                        [--mem-gb 4] [--jobs 3]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import resource
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
INSTANCES = os.path.join(HERE, "..", "instances")


def run_one(path, config, timeout, mem_gb, brute):
    def limits():
        cap = int(mem_gb * 1024 ** 3)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    cmd = [sys.executable, os.path.join(HERE, "qbf_run.py"), path, "--config", config,
           "--timeout", str(timeout)] + (["--brute"] if brute else [])
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 60, preexec_fn=limits)
        if p.returncode == 0:
            rep = json.loads(p.stdout)
        else:
            err = p.stderr.strip().splitlines()[-1:] or ["?"]
            rep = {"status": "memout" if "MemoryError" in p.stderr else "crash", "error": err[0]}
    except subprocess.TimeoutExpired:
        rep = {"status": "timeout"}
    rep.setdefault("instance", os.path.basename(path))
    rep["config"] = config
    rep["set"] = os.path.basename(os.path.dirname(path))
    rep["elapsed"] = round(time.time() - t0, 3)
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--set", required=True)
    ap.add_argument("--configs", default="solo,pa,pa+clauses,pa+cubes,pa+hints,full")
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--mem-gb", type=float, default=4)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--only", help="substring filter on instance names")
    a = ap.parse_args()
    paths = sorted(glob.glob(os.path.join(INSTANCES, a.set, "*.qdimacs")))
    if a.only:
        paths = [p for p in paths if a.only in os.path.basename(p)]
    done = set()
    if os.path.exists(a.out):
        with open(a.out) as fh:
            for line in fh:
                r = json.loads(line)
                done.add((r["instance"], r["config"]))
    todo = [(p, c) for c in a.configs.split(",") for p in paths if (os.path.basename(p), c) not in done]
    print(f"{len(todo)} runs to do ({len(done)} already done)", flush=True)
    brute = a.set == "small" or a.set == "structured"
    with ThreadPoolExecutor(a.jobs) as ex, open(a.out, "a") as fh:
        futs = [ex.submit(run_one, p, c, a.timeout, a.mem_gb, brute) for p, c in todo]
        for f in futs:
            r = f.result()
            fh.write(json.dumps(r) + "\n")
            fh.flush()
            mark = ""
            if "brute_force" in r and r.get("answer") and r["answer"] != r["brute_force"]:
                mark = "  MISMATCH"
            if r.get("answer") and not r.get("certificate_checked"):
                mark += "  CERTIFICATE NOT CHECKED"
            print(f"{r['config']:11} {r['instance']:32} {r['status']:9} {str(r.get('answer')):6} "
                  f"{r.get('wall', '-')!s:>8}{mark}", flush=True)


if __name__ == "__main__":
    main()
