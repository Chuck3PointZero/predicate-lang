# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

spec = importlib.util.spec_from_file_location(
    "dependency_audit", Path(__file__).resolve().parents[1] / "tools/audit_dependencies.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


@pytest.mark.parametrize("vulns,code,expected", [
    ([], 0, 0),
    ([{"id": "PYSEC-1", "aliases": ["CVE-1"]}], 1, 1),
    ([], 1, 2),
    ([], 2, 2),
])
def test_audit_outcomes_and_both_requirement_sets(vulns, code, expected, capsys):
    def run(command, check):
        paths = [command[i+1] for i, arg in enumerate(command) if arg == "-r"]
        assert {Path(path).name for path in paths} == {"requirements.txt", "requirements-dev.txt"}
        Path(command[-1]).write_text(json.dumps({"dependencies": [
            {"name": "example", "version": "1", "vulns": vulns}]}))
        return CompletedProcess(command, code)
    assert audit.main(run) == expected
    captured = capsys.readouterr()
    if expected == 2:
        assert "failed" in captured.err
        assert "0 distinct" not in captured.out


def test_advisory_aliases_and_duplicate_records_are_counted_once():
    report = {"dependencies": [{"name": "pytest", "version": "8.4.2", "vulns": [
        {"id": "PYSEC-1", "aliases": ["CVE-1"]},
        {"id": "GHSA-1", "aliases": ["CVE-1"]},
        {"id": "PYSEC-1", "aliases": ["CVE-1"]}]}]}
    assert audit.findings(report) == [("pytest", "8.4.2", ["CVE-1", "GHSA-1", "PYSEC-1"])]


@pytest.mark.parametrize("report", ["not json", '{"dependencies": []}',
    '{"dependencies": [{"skip_reason": "unavailable"}]}'])
def test_invalid_or_partial_reports_fail_closed(report):
    def run(command, check):
        Path(command[-1]).write_text(report)
        return CompletedProcess(command, 0)
    assert audit.main(run) == 2
