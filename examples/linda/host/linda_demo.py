"""One-command demo: start a server and run clients against it over REST and WebSocket.

A monitor subscribes to ("result", ?int, ?int) with `event` before the work starts, so it
sees every result even though the master takes each one; its total must match the
master's. A second monitor holds a short lease without renewing it and sees it expire.

    python examples/linda/host/linda_demo.py [--tasks 40] [--workers 4]

Exits non-zero if any client reports a failure or an answer is wrong.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import linda_client  # noqa: E402  (also puts the repository root on sys.path)
import linda  # noqa: E402


async def demo(tasks, workers):
    runner, url, spaces = await linda.start()
    space = spaces.get("default")
    print(f"server  {url}")
    ok = True
    try:
        start = time.perf_counter()
        results_pattern = [("str", "result"), ("?int", ""), ("?int", "")]
        monitor = asyncio.create_task(linda_client.run_client(
            url, "rest", "monitor",
            [("Watch", {"pattern": results_pattern, "expect": tasks, "lease": 1000, "renew": True})],
            name="monitor", poll=1.0))
        lapse = asyncio.create_task(linda_client.run_client(
            url, "ws", "monitor",
            [("Watch", {"pattern": [("str", "never")], "expect": 1, "lease": 500, "renew": False})],
            name="lapse"))
        while len(space.subscriptions()) < 2:     # watch from the start
            await asyncio.sleep(0.01)
        jobs = [linda_client.run_client(url, "ws" if i % 2 == 0 else "rest", "worker", name=f"worker-{i}")
                for i in range(workers)]
        jobs.append(linda_client.run_client(url, "ws", "master",
                                            [("Job", {"tasks": tasks, "workers": workers})], name="master"))
        jobs.append(linda_client.run_client(url, "rest", "evaluator", [("Compute", {"n": 30})],
                                            name="evaluator"))
        results = await asyncio.gather(*jobs)
        watched = await asyncio.gather(monitor, lapse)
        names = [f"worker-{i} ({'ws' if i % 2 == 0 else 'rest'})" for i in range(workers)]
        names += ["master (ws)", "evaluator (rest)", "monitor (rest)", "lapse (ws)"]
        for name, (summary, failures) in zip(names, results + watched):
            print(f"  {name:18} {summary}")
            for tag, status in failures:
                ok = False
                print(f"      failed {tag}: {status}")
        expected = sum(i * i for i in range(1, tasks + 1))
        if (results[-2][0] != f"sum of squares of 1..{tasks} = {expected}"
                or results[-1][0] != "fib(30) = 832040"
                or watched[0][0] != f"saw {tasks} match(es), total {expected}"
                or watched[1][0] != "lease expired after 0 match(es)"):
            ok = False
            print("  WRONG ANSWER")
        print(f"done in {time.perf_counter() - start:.2f}s; space now holds {space.tuples()}")
    finally:
        await runner.cleanup()
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, default=40)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    sys.exit(0 if asyncio.run(demo(a.tasks, a.workers)) else 1)


if __name__ == "__main__":
    main()
