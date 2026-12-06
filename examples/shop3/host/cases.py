"""The stage 2 cases: each is a problem for one of the port's domains, matching a problem in
oracle/cases.lisp (and SHOP3's own ordering and immediate examples). `oracle()` parses the output
SHOP3 4.3.1 printed for them (oracle/cases-4.3.1.txt)."""
from __future__ import annotations

import os

from shop3_host import atom, task

HERE = os.path.dirname(os.path.abspath(__file__))
ORACLE = os.path.join(os.path.dirname(HERE), "oracle", "cases-4.3.1.txt")

_ORDER_INIT = [atom("p", "a"), atom("p", "b"), atom("q", "c"), atom("q", "d"), atom("r", "e"), atom("r", "f")]
_FOO = [atom("foo", 1), atom("foo", 3), atom("foo", -2)]
_ALT = [atom("alt", "a", 1), atom("alt", "b", 2), atom("alt", "c", 3)]

# name -> (domain, root tasks, initial atoms, root kind)
CASES = {
    "order-1": ("order", [task("pick")], _ORDER_INIT, "ordered"),
    "order-2": ("order", [task("pick"), task("pick")], _ORDER_INIT, "ordered"),
    "add-1": ("addorder", [task("go")], [atom("f", 0), atom("f", 2)], "ordered"),
    "add-2": ("addorder", [task("bumpgo")], [atom("f", 0), atom("f", 2)], "ordered"),
    "p1": ("ab", [task("a-and-b", "smurf")], [], "ordered"),
    "p2": ("ab", [task("a", "smurf"), task("b", "smurf")], [], "unordered"),
    "p3": ("ab", [task("a-and-b", "smurf")], [atom("foo", "smurf")], "ordered"),
    "nested-1": ("nested", [task("top")], [], "ordered"),
    "nested-2": ("nested", [task("m1"), task("!e")], [], "unordered"),
    "failing-1": ("failing", [task("top")], [], "ordered"),
    "failing-2": ("failing", [task("top2")], [], "ordered"),
    "empties-1": ("empties", [task("top")], [], "ordered"),
    "empties-2": ("empties", [task("top-end")], [], "ordered"),
    "empties-3": ("empties", [task("mid")], [], "ordered"),
    "costs-1": ("costs", [task("go")], [], "ordered"),
    "imm-1": ("imm", [task("top")], [], "ordered"),
    "test-immediate": ("test_immediate", [task("t1"), task("t2")], [], "unordered"),
    "test-immediate-2": ("test_immediate", [task("t2"), task("t1")], [], "unordered"),
    "force-immediate": ("force_immediate", [task("top-level")], [], "ordered"),
    "prot-1": ("prot", [task("guarded")], [atom("x")], "ordered"),
    "prot-2": ("prot", [task("violated")], [atom("x")], "ordered"),
    "prot-3": ("prot", [task("violated-or-not")], [atom("x")], "ordered"),
    "prot-4": ("prot", [task("negguard")], [], "ordered"),
    "prot-5": ("prot", [task("negrelease")], [], "ordered"),
    "prot-6": ("prot", [task("double")], [atom("x")], "ordered"),
    "dup2-1": ("dup2", [task("top")], [], "ordered"),
    "dup-1": ("dup", [task("top")], [], "ordered"),
    "logic-or": ("logic", [task("t-or")], [atom("a", 1), atom("b", 1), atom("b", 2), atom("a", 3)], "ordered"),
    "logic-not": ("logic", [task("t-and-not")], [atom("a", 1), atom("a", 2), atom("b", 1)], "ordered"),
    "logic-forall-yes": ("logic", [task("t-forall")],
                         [atom("c", 1), atom("c", 2), atom("d", 1), atom("d", 2), atom("d", 3)], "ordered"),
    "logic-forall-no": ("logic", [task("t-forall")], [atom("c", 1), atom("c", 2), atom("d", 1)], "ordered"),
    "logic-forall-empty": ("logic", [task("t-forall")], [atom("d", 1)], "ordered"),
    "sort-p1": ("sort_ex", [task("a")], _FOO, "ordered"),
    "sort-p2": ("sort_ex", [task("b")], _FOO, "ordered"),
    "sort-p2-reverse": ("sort_ex", [task("b1")], _FOO, "ordered"),
    "sort-p3": ("sort_ex", [task("c")], _FOO, "ordered"),
    "sort-p5": ("sort_ex", [task("d-fixed")],
                [atom("foo", 1), atom("quality", "preferred", 1), atom("foo", 3),
                 atom("quality", "unpreferred", 3), atom("foo", -2), atom("quality", "preferred", -2)], "ordered"),
}

# Recorded in the oracle but not ported (see README): logic-forall-pick (order of satisfiers when
# `and` has a forall), sort-p4 (SHOP3 itself signals an error), unbound-1 (atoms with two numbers).


def fmt_num(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def fmt_plan(ops):
    """The port's plan, in the oracle's notation: `op arg arg ; op arg`, numbers last."""
    return " ; ".join(" ".join([o[0], *o[1], *[fmt_num(n) for n in o[2]]]) for o in ops)


def oracle(path=ORACLE):
    """{(case, mode): {"plans": [(cost, plan)], "expansions": int, "error": str | None}}."""
    out, cur = {}, None
    for line in open(path):
        line = line.rstrip("\n")
        if line.startswith("CASE "):
            _, name, mode, _ = line.split()
            cur = out[(name, mode)] = {"plans": [], "expansions": None, "error": None}
        elif line.startswith("STATS "):
            cur["expansions"] = int(line.split()[4]) if line.split()[1] != "none" else None
        elif line.startswith("ERROR "):
            cur["error"] = line[6:]
        elif line.startswith("PLAN "):
            cost, _, plan = line[5:].partition(" | ")
            cur["plans"].append((float(cost), plan.strip()))
    return out


BLOCKS_ORACLE = os.path.join(os.path.dirname(HERE), "oracle", "blocks-4.3.1.txt")
BLOCKS_JSON = os.path.join(os.path.dirname(HERE), "oracle", "blocks-cases.json")


def blocks_problem(p):
    """(tasks, init atoms) for one problem of oracle/blocks-cases.json, as achieve-goals needs them."""
    init = [(a[0], list(a[1:]), None) for a in p["state"]]
    goals = "(" + " ".join("(" + " ".join(g) + ")" for g in p["goals"]) + ")"
    return [task("achieve-goals", goals)], init


LOGISTICS_ORACLE = os.path.join(os.path.dirname(HERE), "oracle", "logistics-4.3.1.txt")
LOGISTICS_JSON = os.path.join(os.path.dirname(HERE), "oracle", "logistics-cases.json")


def logistics_problem(p):
    """(tasks, init atoms) for one problem of oracle/logistics-cases.json (or the same shape read from
    SHOP3's own problem files): atoms are (pred, args...), tasks are (name, args...)."""
    init = [(a[0], list(a[1:]), None) for a in p["state"]]
    return [task(t[0], *t[1:]) for t in p["tasks"]], init


LOGISTICS_DIR = "/home/user/shop-planner/shop3/shop3/examples/logistic/"


def shop3_logistics_problems(size):
    """The ten problems of SHOP3's own examples/logistic/Log_ran_problems_<size>.lisp, read from a clone of
    SHOP3 (not copied into this repository): {name: {"state": [...], "tasks": [...], "root": "unordered"}}
    with lowercase atoms. Their package tasks are one (:unordered ...) list."""
    import re
    text = open(f"{LOGISTICS_DIR}Log_ran_problems_{size}.lisp").read()
    out = {}
    for m in re.finditer(r"\(defproblem (\S+) logistics\s*\((.*?)\)\s*\(\s*:unordered\s*((?:\(:task[^()]*\)\s*)+)\)\s*\)",
                         text, re.S):
        atoms = [a.lower().split() for a in re.findall(r"\(([^()]+)\)", m.group(2))]
        tasks = [t.lower().split() for t in re.findall(r"\(:task\s+([^()]+)\)", m.group(3))]
        out[m.group(1).lower()] = {"state": atoms, "tasks": tasks, "root": "unordered"}
    return out
