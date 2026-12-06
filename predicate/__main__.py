# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Command line: python -m predicate {check,build,test,run} <project>"""
from __future__ import annotations

import argparse
import json
import sys

from .compiler import build, load_program
from .errors import CheckFailed


def _report(diags, sources):
    for d in diags:
        print(d.render(sources), file=sys.stderr)
        print(file=sys.stderr)


def _build(args):
    try:
        path, diags, proj = build(args.project)
    except CheckFailed as e:
        from .compiler import load_project
        try:
            sources = load_project(args.project).sources
        except CheckFailed:
            sources = {}
        _report(e.diags, sources)
        errs = sum(d.severity == "error" for d in e.diags)
        print(f"{errs} error(s) · {len(e.diags) - errs} warning(s)", file=sys.stderr)
        sys.exit(1)
    warnings = [d for d in diags if d.severity == "warning"]
    if warnings and not args.quiet:
        _report(warnings, proj.sources)
    if args.strict and warnings:
        sys.exit(1)
    return path, proj, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(prog="predicate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "build", "test", "run"):
        p = sub.add_parser(name)
        p.add_argument("project")
        p.add_argument("--strict", action="store_true", help="lint warnings fail")
        p.add_argument("-q", "--quiet", action="store_true", help="hide lint warnings")
        if name == "test":
            p.add_argument("-k", dest="pattern")
        if name == "run":
            p.add_argument("--facts", help="file of fact literals, one per line (.pred syntax)")
            p.add_argument("--agent")
            p.add_argument("--roles", default="")
            p.add_argument("--budget", type=int)
            p.add_argument("--require-quiescent", action="store_true",
                           help="exit 2 unless execution reaches quiescence (including intentional halt)")
            p.add_argument("--trace", action="store_true")
            p.add_argument("--json", action="store_true")
            p.add_argument("--judge", action="append", default=[], metavar="BACKEND=URL",
                           help="answer judgments: send the program's `backend BACKEND` to a laya-serve at "
                                "URL (repeatable; the key is read from $LAYA_API_KEY). Without it, "
                                "JudgmentRequest facts stay pending")
            p.add_argument("--judge-timeout", type=float, default=10.0,
                           help="seconds a judgment may take before it is an abstention (default 10)")
            p.add_argument("--judge-journal", help="append every judgment, with its inputs, to this JSONL file")
    args = ap.parse_args(argv)

    path, proj, warnings = _build(args)
    if args.cmd in ("check", "build"):
        prog = load_program(path, proj.root)
        print(f"{args.cmd}  {len(proj.files)} files · {len(prog.rules)} rules · "
              f"{len(prog.exprs)} expressions · {len(prog.tests)} tests · "
              f"{len(warnings)} warning(s)")
        print(f"python  {path}")
        return
    prog = load_program(path, proj.root)
    if args.cmd == "test":
        from .runtime.testing import run_tests
        res = run_tests(prog, args.pattern)
        sys.exit(0 if all(r.ok for r in res) else 1)
    if args.cmd == "run":
        from .parser import Parser
        from .runtime.engine import Engine
        from .compiler import Compiler, load_project
        eng = Engine(prog, agent=args.agent, roles=[r for r in args.roles.split(",") if r],
                     watch=args.trace, judge_backend=_judge_worker(args, prog))
        if args.facts:
            with open(args.facts, encoding="utf-8") as f:
                src = f.read()
            facts = _parse_facts(src, args.facts, proj)
            for t, s in facts:
                eng.assert_fact(t, s)
        res = eng.run(args.budget)
        outs = [f for f in eng.facts() if prog.tmap[f.template].is_output]
        status = ("quiescent" if res.quiescent else "halted" if res.halted
                  else "budget_stopped" if res.budget_hit else "stopped")
        if args.json:
            print(json.dumps({"status": status, "fired": len(res.fired), "quiescent": res.quiescent,
                              "budget_hit": res.budget_hit,
                              "halted": res.halted, "outputs": [repr(o) for o in outs]}, indent=2))
        else:
            for o in outs:
                print(f"  {o!r}")
            print(f"{status} · {len(res.fired)} firings"
                  + (f" · halted: {res.halted}" if res.halted else ""))
        if args.require_quiescent and not res.quiescent:
            sys.exit(2)


def _judge_worker(args, prog):
    """A judgment worker from --judge options, or None when none were given."""
    if not args.judge:
        return None
    from .judge import JudgeError, LayaBackend, Worker
    backends = {}
    for spec in args.judge:
        name, sep, url = spec.partition("=")
        if not sep or not name or not url.startswith(("http://", "https://")):
            print(f"error: --judge expects BACKEND=http(s)://URL, got {spec!r}", file=sys.stderr)
            sys.exit(1)
        backends[name] = LayaBackend(url)
    try:
        return Worker(prog, backends, timeout=args.judge_timeout, journal_path=args.judge_journal)
    except JudgeError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


def _parse_facts(src, path, proj):
    """Parse a facts file: fact literals, evaluated with the project's constants."""
    from .parser import Parser
    from .compiler import Compiler
    p = Parser(src, path)
    lits = []
    p.skip_nl()
    while p.tok.kind != "EOF":
        lits.append(p.fact_lit())
        p.skip_nl()
    c = Compiler(proj)
    c.collect()
    code = c.facts_code(lits, next(iter(c.modules)))
    if any(d.severity == "error" for d in c.diags):
        _report(c.diags, {path: src})
        sys.exit(1)
    from .runtime import ops as _o, values as _v  # noqa: F401 - used by eval'd code
    env = {"_o": _o, "_v": _v}
    return eval(code, env)  # noqa: S307 - code generated by our own compiler


if __name__ == "__main__":
    main()
