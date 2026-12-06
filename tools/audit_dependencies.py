# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Audit both pin sets; fail visibly on advisories or scanner/report failures."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def findings(report):
    """Coalesce repeated IDs and alias-linked advisories within each package."""
    result = []
    for package in report["dependencies"]:
        groups = []
        for vuln in package["vulns"]:
            ids = {vuln["id"], *vuln.get("aliases", [])}
            merged = [group for group in groups if group & ids]
            for group in merged:
                ids.update(group)
                groups.remove(group)
            groups.append(ids)
        result.extend((package["name"], package["version"], sorted(ids)) for ids in groups)
    return result


def main(run=subprocess.run):
    with tempfile.TemporaryDirectory(prefix="predicate-audit-") as directory:
        output = Path(directory) / "report.json"
        command = [sys.executable, "-m", "pip_audit", "--disable-pip", "--no-deps",
                   "-r", str(ROOT / "requirements.txt"),
                   "-r", str(ROOT / "requirements-dev.txt"),
                   "--format", "json", "--output", str(output)]
        try:
            completed = run(command, check=False)
            if completed.returncode not in (0, 1):
                raise ValueError(f"scanner exited {completed.returncode}")
            report = json.loads(output.read_text())
            packages = report["dependencies"]
            # A partial scan must never look like a successful clean scan.
            if not packages or any(p.get("skip_reason") for p in packages):
                raise ValueError("empty or incomplete dependency audit")
            issues = findings(report)
            if completed.returncode == 1 and not issues:
                raise ValueError("scanner failed without advisory findings")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"Dependency audit failed: {exc}", file=sys.stderr)
            return 2
        print(f"Audited {len(packages)} packages across runtime and contributor requirements.")
        for name, version, ids in issues:
            print(f"{name}=={version}: {', '.join(ids)}")
        print(f"{len(issues)} distinct package/advisory findings.")
        return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
