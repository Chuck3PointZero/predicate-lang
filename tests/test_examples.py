# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Every .pred project is a test of the language: build it and run its .pred tests."""
import os

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.testing import run_tests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# every .pred project in the repository: the examples, and the Linda service's space
EXAMPLES = sorted(os.path.relpath(d, ROOT)
                  for top in ("examples", "linda")
                  for d, _dirs, files in os.walk(os.path.join(ROOT, top))
                  if "predicate.toml" in files and ".predicate" not in d)


def _cases():
    for ex in EXAMPLES:
        path, _diags, proj = build(os.path.join(ROOT, ex))
        prog = load_program(path, proj.root)
        for tc in prog.tests:
            yield pytest.param(prog, tc.name, id=f"{ex}::{tc.module}::{tc.name}")


@pytest.mark.parametrize("prog,name", list(_cases()))
def test_pred(prog, name):
    # run_tests selects by substring, so ask for this one and pick it out exactly: running the whole
    # project for every case made a project's cost grow with the square of its test count
    [outcome] = [r for r in run_tests(prog, name, verbose=False) if r.test.name == name]
    assert outcome.ok, outcome.message
