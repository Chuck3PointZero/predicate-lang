# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Exercise completion reporting through the actual CLI process."""
import json
import subprocess
import sys

import pytest


def project(tmp_path, outcome):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text('''module m
template Out: state, output { value: int }
rule first
when
 not Out()
then
 assert Out(value: 1) keep
''' + (' halt "intentional stop"\n' if outcome == "halted" else "") + '''end
rule second
when
 Out(value: 1)
then
 assert Out(value: 2) keep
end
''')
    return tmp_path


def run(path, *args):
    return subprocess.run([sys.executable, "-m", "predicate", "run", str(path),
                           "--json", "-q", *args], capture_output=True, text=True)


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("status", ["quiescent", "budget_stopped", "halted"])
def test_cli_completion_json_and_exit(tmp_path, strict, status):
    p = project(tmp_path, status)
    args = ["--require-quiescent"] if strict else []
    if status == "budget_stopped":
        args += ["--budget", "1"]
    result = run(p, *args)
    assert result.returncode == (2 if strict and status != "quiescent" else 0), result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == status
    assert data["quiescent"] == (status == "quiescent")
    assert data["budget_hit"] == (status == "budget_stopped")
    assert data["halted"] == ("intentional stop" if status == "halted" else None)
    assert data["fired"] == (2 if status == "quiescent" else 1)
    assert "Out(value: 1)" in data["outputs"]  # partial work remains observable
    assert len(data["outputs"]) == (2 if status == "quiescent" else 1)


@pytest.mark.parametrize("strict", [False, True])
def test_runtime_error_never_reports_success(tmp_path, strict):
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "ext.py").write_text('def fail():\n    raise RuntimeError("test failure")\n')
    (tmp_path / "m.pred").write_text('''module m
extern python "ext" { fn fail() -> int }
template Out: state, output { value: int }
rule broken
when
 not Out()
then
 assert Out(value: fail())
end
''')
    result = run(tmp_path, *(["--require-quiescent"] if strict else []))
    assert result.returncode != 0
    assert "test failure" in result.stderr
    assert not result.stdout.strip()
