# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Artifact changes cannot silently reuse native inventory evidence."""
import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "native_inventory", Path(__file__).resolve().parents[1] / "tools/native_inventory.py")
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


@pytest.fixture
def installed(tmp_path, monkeypatch):
    binary = tmp_path / "native.so"
    binary.write_bytes(b"reviewed native component")
    (tmp_path / "requirements.txt").write_text("sample==1.0 --hash=sha256:" + "a" * 64 + "\n")
    (tmp_path / "requirements-dev.txt").write_text("-r requirements.txt\n")
    dist = SimpleNamespace(version="1.0", locate_file=lambda path: tmp_path / path)
    monkeypatch.setattr(inventory.metadata, "distribution", lambda name: dist)
    document = {"runtime_packages": [{"name": "sample", "version": "1.0",
        "artifact": {"sha256": "a" * 64},
        "native_files": [{"path": "native.so", "sha256": inventory.sha256(binary.read_bytes())}]}]}
    return tmp_path, binary, dist, document


def test_installed_native_inventory_verifies_bytes_and_pins(installed):
    root, binary, _, document = installed
    assert inventory.check(document, root) == (1, 1)
    binary.write_bytes(b"different native component")
    with pytest.raises(ValueError, match="binary differs"):
        inventory.check(document, root)


@pytest.mark.parametrize("change", ["version", "artifact", "missing"])
def test_dependency_update_requires_inventory_update(installed, change):
    root, _, _, document = installed
    requirements = {
        "version": "sample==2.0\n",
        "artifact": "sample==1.0 --hash=sha256:" + "b" * 64 + "\n",
        "missing": "sample==1.0\nadditional==1.0\n",
    }
    (root / "requirements.txt").write_text(requirements[change])
    with pytest.raises(ValueError, match="inventory"):
        inventory.check(document, root)


def test_wrong_installed_version_fails(installed):
    root, _, dist, document = installed
    dist.version = "2.0"
    with pytest.raises(ValueError, match="installed version"):
        inventory.check(document, root)


def test_generation_checks_downloaded_artifact_before_inspection(monkeypatch):
    monkeypatch.setattr(inventory, "urlopen", lambda *args, **kwargs: io.BytesIO(b"changed artifact"))
    report = {"install": [{"metadata": {"name": "clipspy", "version": "1.0.6"},
        "download_info": {"url": "https://files.pythonhosted.org/packages/example.whl",
                          "archive_info": {"hashes": {"sha256": "a" * 64}}}}]}
    with pytest.raises(ValueError, match="artifact hash mismatch"):
        inventory.generate(report)
