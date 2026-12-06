"""One-command demo: start a server and run clients against it over REST and WebSocket.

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

import linda_client  # noqa: E402
import linda_server  # noqa: E402


async def demo(tasks, workers):
    runner, url, space = await linda_server.start()
    print(f"server  {url}")
    ok = True
    try:
        start = time.perf_counter()
        jobs = [linda_client.run_client(url, "ws" if i % 2 == 0 else "rest", "worker", name=f"worker-{i}")
                for i in range(workers)]
        jobs.append(linda_client.run_client(url, "ws", "master",
                                            [("Job", {"tasks": tasks, "workers": workers})], name="master"))
        jobs.append(linda_client.run_client(url, "rest", "evaluator", [("Compute", {"n": 30})],
                                            name="evaluator"))
        results = await asyncio.gather(*jobs)
        names = [f"worker-{i} ({'ws' if i % 2 == 0 else 'rest'})" for i in range(workers)]
        for name, (summary, failures) in zip(names + ["master (ws)", "evaluator (rest)"], results):
            print(f"  {name:18} {summary}")
            for tag, status in failures:
                ok = False
                print(f"      failed {tag}: {status}")
        expected = sum(i * i for i in range(1, tasks + 1))
        if results[-2][0] != f"sum of squares of 1..{tasks} = {expected}" or results[-1][0] != "fib(30) = 832040":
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
