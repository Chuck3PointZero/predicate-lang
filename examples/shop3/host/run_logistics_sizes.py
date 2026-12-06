"""Run the port on SHOP3's own logistics problems (examples/logistic/Log_ran_problems_<size>.lisp, read from a
clone of SHOP3) and compare each with SHOP3 4.3.1's recorded run (oracle/logistics-4.3.1.txt): the plan, its cost,
and SHOP3's expansion count. One line per problem is appended to the results file as it finishes.

    python run_logistics_sizes.py RESULTS WORKER NWORKERS SIZE [SIZE ...]

Problem j (in size order) goes to worker j % NWORKERS, so several workers can share the list."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
from cases import LOGISTICS_ORACLE, fmt_plan, logistics_problem, oracle, shop3_logistics_problems  # noqa: E402
from shop3_host import expansions, load, plan  # noqa: E402


# The project budget (predicate.toml, 2,000,000 firings) stops a long search with the plan still "searching";
# problems of 35 packages and up need more, so this run asks for far more.
FIRINGS = 500_000_000


def main():
    results, worker, workers = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    sizes = [int(s) for s in sys.argv[4:]]
    want = oracle(LOGISTICS_ORACLE)
    prog = load()
    jobs = [(s, k) for s in sizes for k in range(1, 11)]
    if os.environ.get("LOGISTICS_JOBS"):      # e.g. LOGISTICS_JOBS=35:1,35:2 runs just those
        jobs = [tuple(int(x) for x in j.split(":")) for j in os.environ["LOGISTICS_JOBS"].split(",")]
    for j, (size, k) in enumerate(jobs):
        if j % workers != worker:
            continue
        name = f"log-ran-{size}-{k}"
        problem = shop3_logistics_problems(size)[name]
        tasks, init = logistics_problem(problem)
        t0 = time.time()
        r = plan(prog, "logistics", tasks, init, mode="first", root="unordered", firings=FIRINGS)
        got = [(c, fmt_plan(p)) for c, p in zip(r["costs"], r["plans"])]
        w = want[(name, "first")]
        ok = got == w["plans"] and expansions(r) == w["expansions"]
        verdict = "MATCH" if ok else ("DIFFER" if r["status"] == "solved" else "UNFINISHED")
        with open(results, "a") as f:
            f.write(f"{name} {verdict} status={r['status']} expansions={expansions(r)}/"
                    f"{w['expansions']} backtracks={r['backtracks']} seconds={time.time() - t0:.0f}\n")


main()
