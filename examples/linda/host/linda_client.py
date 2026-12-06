"""The bag-of-tasks client: runs this example's client .pred program (../client) against a
Linda server, using the service's runner (linda.client.run_program).

Run:  python linda_client.py --server http://127.0.0.1:8765 --transport ws --role worker
      python linda_client.py --server ... --role master --tasks 20 --workers 3
      python linda_client.py --server ... --role evaluator --n 30
      LINDA_KEY=... python linda_client.py --server ... --space alpha --role worker
      python linda_client.py --server ... --role monitor --watch '["result", {"?": "int"}, {"?": "int"}]' \
                             --expect 10 --lease 2000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)

from linda.client import NotificationOverflow, api_base, run_program, ws_url  # noqa: E402,F401  (re-exported for tests)
from linda.wire import to_fields  # noqa: E402
from predicate.compiler import build, load_program  # noqa: E402

_PROGRAMS: dict[str, object] = {}


def load_client_program(project=None):
    project = os.path.abspath(project or os.path.join(HERE, "..", "client"))
    if project not in _PROGRAMS:
        path, _diags, proj = build(project)
        _PROGRAMS[project] = load_program(path, proj.root)
    return _PROGRAMS[project]


async def run_client(server, transport, role, facts=(), name=None, ssl_ctx=None, poll=20.0,
                     program=None, tick_interval=0.1, space=None, key=None):
    """Run this example's program in one role; returns (summary, failures)."""
    return await run_program(server, transport, program or load_client_program(),
                             [("Role", {"name": role})] + list(facts),
                             name or f"{role}-{uuid.uuid4().hex[:6]}", ssl_ctx, poll,
                             tick_interval, space, key)


def main():
    ap = argparse.ArgumentParser(description="Linda client running a .pred program")
    ap.add_argument("--server", required=True)
    ap.add_argument("--transport", choices=["ws", "rest"], default="ws")
    ap.add_argument("--role", choices=["master", "worker", "evaluator", "monitor"], required=True)
    ap.add_argument("--name")
    ap.add_argument("--tasks", type=int, default=10)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--n", type=int, default=25)
    ap.add_argument("--watch", default='["result", {"?": "int"}, {"?": "int"}]',
                    help="monitor: the pattern to subscribe to (JSON)")
    ap.add_argument("--expect", type=int, default=10, help="monitor: stop after this many matches")
    ap.add_argument("--lease", type=int, default=2000, help="monitor: lease in milliseconds")
    ap.add_argument("--no-renew", action="store_true", help="monitor: let the lease expire")
    ap.add_argument("--space", help="the space to use (default: the server's default space)")
    ap.add_argument("--key", default=os.environ.get("LINDA_KEY"),
                    help="API key (default: $LINDA_KEY; prefer the variable, it stays out of ps)")
    ap.add_argument("--cafile", help="trust this certificate (self-signed servers)")
    a = ap.parse_args()
    facts = {"master": [("Job", {"tasks": a.tasks, "workers": a.workers})],
             "evaluator": [("Compute", {"n": a.n})], "worker": [],
             "monitor": [("Watch", {"pattern": to_fields(json.loads(a.watch))[0], "expect": a.expect,
                                    "lease": a.lease, "renew": not a.no_renew})]}[a.role]
    ctx = ssl.create_default_context(cafile=a.cafile) if a.cafile else None
    try:
        summary, failures = asyncio.run(run_client(a.server, a.transport, a.role, facts, a.name, ctx,
                                                  space=a.space, key=a.key))
    except NotificationOverflow as exc:
        print(f"{a.name or a.role}: {exc}; refresh application state before restarting", file=sys.stderr)
        sys.exit(1)
    print(f"{a.name or a.role}: {summary}")
    for tag, status in failures:
        print(f"  failed {tag}: {status}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
