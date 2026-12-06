#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Plant a bug in the engine, run the test suite, and report whether anything noticed.

    python tools/plant_bugs.py              # every planted bug, whole suite, stops at the first failure
    python tools/plant_bugs.py threshold    # only those whose name contains "threshold"

A green suite says only that the tests that exist pass. This asks the other question: if the code
were wrong in a way the spec rules out, would a test fail? Each entry below changes one thing the
spec states, in the working tree, runs `pytest tests -x`, and puts the file back. It is a manual spot
check, not part of CI: a MISSED line means a behaviour with no test, so write one (see
docs/testing.md for the two this found). The list is short on purpose and is not a coverage claim.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (name, file, text as it stands, replacement)
BUGS = [
    ("threshold: conf >= threshold becomes conf > threshold", "predicate/runtime/engine.py",
     "float(conf) >= j.threshold", "float(conf) > j.threshold"),
    ("regex: fullmatch becomes match (a prefix matches)", "predicate/runtime/ops.py",
     "return pattern.regex().fullmatch(str(x)) is not None", "return pattern.regex().match(str(x)) is not None"),
    ("verdict: Escalate now beats Deny", "predicate/runtime/engine.py",
     '    if "Deny" in kinds:\n        return "block"\n    if kinds & {"Escalate", "RequireReview"}:\n        return "escalate"',
     '    if kinds & {"Escalate", "RequireReview"}:\n        return "escalate"\n    if "Deny" in kinds:\n        return "block"'),
    ("worker: disagreement between permute orders no longer abstains", "predicate/judge/worker.py",
     "        if len(winners) > 1:", "        if False:"),
    ("worker: the calibration temperature is ignored", "predicate/judge/worker.py",
     'cal.get("temperature", 1.0))', "1.0)"),
]


def main(argv):
    wanted = [b for b in BUGS if not argv or any(a in b[0] for a in argv)]
    missed = 0
    for name, path, old, new in wanted:
        file = ROOT / path
        original = file.read_text()
        if original.count(old) < 1:
            print(f"STALE   {name}: the text to change is no longer in {path}")
            missed += 1
            continue
        file.write_text(original.replace(old, new, 1))
        start = time.time()
        try:
            run = subprocess.run([sys.executable, "-m", "pytest", "tests", "-x", "-q", "-p", "no:cacheprovider"],
                                 cwd=ROOT, capture_output=True, text=True)
        finally:
            file.write_text(original)
        first = next((line for line in run.stdout.splitlines() if line.startswith("FAILED")), "")
        verdict = "CAUGHT" if run.returncode else "MISSED"
        missed += run.returncode == 0
        print(f"{verdict:7} {name}  [{time.time() - start:.0f}s]  {first[:100]}", flush=True)
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
