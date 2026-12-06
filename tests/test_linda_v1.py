# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The frozen Linda v1 (examples/linda_v1) still runs end to end.

Run as a subprocess so its host modules (linda_server, linda_wire, …) stay out of this process."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_linda_v1_demo():
    demo = os.path.join(ROOT, "examples", "linda_v1", "host", "linda_demo.py")
    r = subprocess.run([sys.executable, demo, "--tasks", "12", "--workers", "3"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "sum of squares of 1..12 = 650" in r.stdout
    assert "fib(30) = 832040" in r.stdout
