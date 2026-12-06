# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Generate an artifact inventory from an approved pip report, or verify installation.

Generation downloads wheels from files.pythonhosted.org, verifies their reported
SHA-256, and inspects ELF metadata with readelf without executing the binaries.
--check is offline and checks installed versions/binaries against the inventory.
"""
import argparse
import hashlib
from importlib import metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "docs/security/native-components.json"


def normalized(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def pins(path):
    result = {}
    for line in path.read_text().splitlines():
        if line.startswith("-r "):
            result.update(pins(path.parent / line[3:].strip()))
        elif line and not line.startswith(("#", "--")):
            match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s]+)(.*)", line)
            if not match:
                raise ValueError(f"unrecognized pin in {path.name}")
            hashes = re.findall(r"--hash=sha256:([a-f0-9]{64})", match[3])
            result[normalized(match[1])] = (match[2], hashes)
    return result


def generate(report):
    packages = []
    for record in sorted(report["install"], key=lambda p: normalized(p["metadata"]["name"])):
        name, version = normalized(record["metadata"]["name"]), record["metadata"]["version"]
        artifact = record["download_info"]
        url = urlsplit(artifact["url"])
        expected = artifact["archive_info"]["hashes"]["sha256"]
        if (url.scheme != "https" or url.hostname != "files.pythonhosted.org"
                or not url.path.endswith(".whl") or not re.fullmatch(r"[a-f0-9]{64}", expected)):
            raise ValueError("inventory requires official PyPI wheel URLs and SHA-256 hashes")
        with urlopen(artifact["url"], timeout=60) as response:
            raw = response.read()
        if sha256(raw) != expected:
            raise ValueError(f"artifact hash mismatch: {name}")
        native = []
        with zipfile.ZipFile(io.BytesIO(raw)) as wheel:
            for member in sorted(wheel.namelist()):
                if not re.search(r"\.so(?:\.\d+)*$", member):
                    continue
                binary = wheel.read(member)
                with tempfile.TemporaryDirectory(prefix="predicate-native-") as directory:
                    path = Path(directory) / "component.so"
                    path.write_bytes(binary)
                    result = subprocess.run(["readelf", "-d", str(path)], check=True,
                                            capture_output=True, text=True,
                                            env={**os.environ, "LC_ALL": "C"})
                entry = {"path": member, "sha256": sha256(binary),
                         "elf_needed": sorted(re.findall(r"\(NEEDED\).*\[([^]]+)\]", result.stdout))}
                if name == "clipspy":
                    banners = sorted(set(x.decode("ascii") for x in re.findall(rb"CLIPS \([0-9.]+ [0-9/]+\)", binary)))
                    entry["clips_banner"] = banners
                native.append(entry)
        packages.append({"name": name, "version": version,
                         "artifact": {"url": artifact["url"], "filename": Path(url.path).name, "sha256": expected},
                         "native_files": native})
    clips = next((p for p in packages if p["name"] == "clipspy"), None)
    if clips is None:
        raise ValueError("the runtime inventory must contain clipspy")
    banners = [b for n in clips["native_files"] for b in n.get("clips_banner", [])]
    versions = sorted(set(re.findall(r"CLIPS \(([0-9.]+) ", " ".join(banners))))
    return {"schema": "predicate-native-inventory-v1",
            "scope": "Approved CPython 3.12 Linux glibc x86_64 runtime wheels; not a full OS SBOM",
            "runtime_packages": packages,
            "clips": {"observed_binary_versions": versions, "version_status": "observed" if versions else "unknown",
                      "upstream": "https://www.clipsrules.net/",
                      "binding_upstream": "https://github.com/noxdafox/clipspy",
                      "source_to_binary_attestation": "unknown",
                      "notes": "Embedded banner identifies the binary's claimed CLIPS version. Exact CLIPS source revision, patches, compiler flags and reproducible build equivalence are unverified."},
            "coverage": {"python_advisories": "separate pip-audit workflow; no native coverage inferred",
                         "native_advisories": "unknown; monthly manual upstream review required",
                         "native_compatibility": "separate tests/test_native_compatibility.py plus full suite and smokes",
                         "static_vendor_components": "unknown beyond the observed CLIPS banner; inspect upstream build inputs during updates",
                         "system_libraries": "ELF NEEDED names recorded; versions and advisories belong to deployment OS inventory"}}


def check(inventory, root=ROOT):
    packages = {p["name"]: p for p in inventory["runtime_packages"]}
    if len(packages) != len(inventory["runtime_packages"]):
        raise ValueError("duplicate package in inventory")
    declared = pins(root / "requirements.txt")
    if set(declared) - packages.keys():
        raise ValueError("runtime requirement is missing from inventory; regenerate and review")
    for name, (version, hashes) in pins(root / "requirements-dev.txt").items():
        if name in packages:
            package = packages[name]
            if package["version"] != version or (hashes and package["artifact"]["sha256"] not in hashes):
                raise ValueError(f"inventory does not match the pinned artifact: {name}")
    for name, package in packages.items():
        dist = metadata.distribution(name)
        if dist.version != package["version"]:
            raise ValueError(f"installed version differs from inventory: {name}")
        for native in package["native_files"]:
            if sha256(dist.locate_file(native["path"]).read_bytes()) != native["sha256"]:
                raise ValueError(f"installed native binary differs from inventory: {name}/{native['path']}")
    return len(packages), sum(len(p["native_files"]) for p in packages.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--report", type=Path, help="approved pip --report JSON to inspect")
    group.add_argument("--check", action="store_true", help="offline installed/pinned artifact verification")
    parser.add_argument("--output", type=Path, default=INVENTORY)
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12) or sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("inventory support is CPython 3.12 / Linux glibc x86_64")
    if args.check:
        packages, binaries = check(json.loads(args.output.read_text()))
        print(f"Verified {packages} runtime packages and {binaries} native binary hashes; native advisory coverage remains unknown")
    else:
        result = generate(json.loads(args.report.read_text()))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(f"Wrote {args.output}; review provenance and native coverage before approval")


if __name__ == "__main__":
    main()
