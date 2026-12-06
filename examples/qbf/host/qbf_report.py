"""Tables from benchmark results (JSONL from qbf_bench.py), as Markdown.

    python qbf_report.py results/small.jsonl results/scaling.jsonl ... > tables.md
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict

CONFIG_ORDER = ["solo", "pa", "pa+clauses", "pa+cubes", "pa+hints", "full", "solo-trusted"]


def load(paths):
    rows = []
    for p in paths:
        with open(p) as fh:
            rows += [json.loads(line) for line in fh if line.strip()]
    return rows


def solved(r):
    return r.get("status") == "answered" and r.get("certificate_checked")


def work(r):
    """(useful events, events driven by another agent's tuples) over the searchers."""
    tot = foreign = 0
    for name, a in (r.get("agents") or {}).items():
        if name in ("C", "K"):
            continue
        tot += a.get("conflict", 0) + a.get("hit", 0) + a.get("prop", 0) + a.get("decision", 0)
        foreign += a.get("foreign_conflict_hit_prop", 0) + a.get("hint_decisions", 0)
    return tot, foreign


def comparison(rows, sets):
    by = defaultdict(dict)
    for r in rows:
        if r["set"] in sets:
            by[r["config"]][r["instance"]] = r
    configs = [c for c in CONFIG_ORDER if c in by]
    insts = sorted({i for c in configs for i in by[c]})
    common = [i for i in insts if all(i in by[c] and solved(by[c][i]) for c in configs)]
    out = [f"Instances: {len(insts)}; solved by every configuration: {len(common)}.", "",
           "| configuration | solved | TRUE | FALSE | wall s (common) | parallel s (common) | space s (common) "
           "| lemmas confirmed | rejected | work from others' tuples |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for c in configs:
        rs = by[c]
        sol = [r for r in rs.values() if solved(r)]
        wall = sum(rs[i]["wall"] for i in common)
        par = sum(rs[i]["parallel"] for i in common)
        sp = sum(rs[i]["space_time"] for i in common)
        conf = sum(r.get("lemmas_confirmed", 0) for r in rs.values())
        rej = sum(r.get("lemmas_rejected", 0) for r in rs.values())
        tot = foreign = 0
        for r in rs.values():
            t, f = work(r)
            tot, foreign = tot + t, foreign + f
        share = f"{100 * foreign / tot:.1f}%" if tot else "-"
        rej_share = f"{100 * rej / (conf + rej):.2f}%" if conf + rej else "-"
        out.append(f"| {c} | {len(sol)} | {sum(r['answer'] == 'TRUE' for r in sol)} | "
                   f"{sum(r['answer'] == 'FALSE' for r in sol)} | {wall:.1f} | {par:.1f} | {sp:.1f} | "
                   f"{conf} | {rej_share} | {share} |")
    return "\n".join(out), by, configs, common


def per_instance(rows, sets, show=("full", "solo")):
    by = defaultdict(dict)
    meta = {}
    for r in rows:
        if r["set"] in sets:
            by[r["instance"]][r["config"]] = r
            if "nvars" in r:
                meta[r["instance"]] = (r["nvars"], r["nclauses"], r.get("brute_force", "-"))
    hdr = "| instance | vars | clauses | truth (brute force) |"
    sep = "|---|---|---|---|"
    for c in show:
        hdr += f" {c}: result | time s | certificate checked |"
        sep += "---|---|---|"
    out = [hdr, sep]
    for inst in sorted(by):
        nv, nc, bf = meta.get(inst, ("-", "-", "-"))
        line = f"| {inst.replace('.qdimacs', '')} | {nv} | {nc} | {bf} |"
        for c in show:
            r = by[inst].get(c)
            if r is None:
                line += " - | - | - |"
                continue
            res = r.get("answer") or r["status"]
            t = r.get("wall", r.get("elapsed"))
            line += f" {res} | {t} | {'yes' if r.get('certificate_checked') else 'no'} |"
        out.append(line)
    return "\n".join(out)


def by_feature(rows, sets, configs, key):
    """Mean speedup (portfolio wall / config wall) on instances both solve, grouped."""
    by = defaultdict(dict)
    for r in rows:
        if r["set"] in sets:
            by[r["instance"]][r["config"]] = r
    groups = defaultdict(lambda: defaultdict(list))
    for inst, rs in by.items():
        base = rs.get("pa")
        if not base or not solved(base):
            continue
        g = key(inst, base)
        for c in configs:
            r = rs.get(c)
            if r and solved(r) and r["wall"] > 0:
                groups[g][c].append(base["wall"] / r["wall"])
    out = ["| group | n | " + " | ".join(configs) + " |", "|---|---|" + "---|" * len(configs)]
    for g in sorted(groups):
        n = max(len(v) for v in groups[g].values())
        cells = []
        for c in configs:
            v = groups[g].get(c, [])
            if v:
                v = sorted(v)
                cells.append(f"{v[len(v) // 2]:.2f}")
            else:
                cells.append("-")
        out.append(f"| {g} | {n} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def main():
    rows = load(sys.argv[1:])
    sets = sorted({r["set"] for r in rows})
    for s in sets:
        print(f"## {s}\n")
        table, _by, configs, _common = comparison(rows, {s})
        print(table + "\n")
        print(per_instance(rows, {s}) + "\n")


if __name__ == "__main__":
    main()
