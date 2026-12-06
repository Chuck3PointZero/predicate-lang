# Native dependency inventory and maintenance

The supported artifact matrix is CPython 3.12 on Linux glibc x86_64 using the
reviewed PyPI wheels, matching the tested contributor environment. The inventory
does not claim support for source builds, musl, ARM, Windows, other Python versions,
or the complete deployment OS. See [native-components.json](native-components.json)
for exact wheel filenames, URLs, SHA-256 digests, runtime package versions, native
member paths/hashes, and ELF dynamic dependencies. This is a component inventory
with explicit coverage gaps, not a claim of a complete SPDX/CycloneDX SBOM.

## What the current evidence establishes

For the selected clipspy 1.0.6 wheel, `clips/_clips.abi3.so` contains the banner
`CLIPS (6.4.2 1/14/25)`. Its ELF dependency names are `libc.so.6` and
`libpthread.so.0`, with no separately dynamically loaded `libclips`. The inventory
records this as an observed binary version. It does not establish the exact CLIPS
source revision, build flags, applied patches, a source-to-binary attestation, or
reproducibility of the upstream build. Those properties remain unknown.

The same inventory records all 13 resolved runtime Python packages and their 11
native binaries. Other statically bundled components inside those extensions are
not exhaustively identified. System dependencies (including glibc, the loader,
libm and the C++ runtime where listed) are external to the wheels; the deployment
owner must inventory and patch their actual OS versions. A dependency name is
not evidence that a particular OS package is current or free of vulnerabilities.

These are three separate signals:

| Signal | Evidence | Limit |
|---|---|---|
| Python advisory result | `tools/audit_dependencies.py` and its CI report | Python package advisories; no native coverage inferred |
| Native behavior compatibility | `tests/test_native_compatibility.py`, full suite, library/A* and Linda smoke checks | Exercises matching, private native APIs, release behavior and truth maintenance; not an advisory scan |
| Native inventory/advisory coverage | Artifact/member hashes, binary banner, monthly review journal | Inventory is verified; native advisory matching and build attestation remain unknown |

## Updating and reproducing the inventory

The repository maintainers own runtime dependency approval; the security
maintainer coordinates native review. Do not use the inventory to approve an
unreviewed package update automatically. First review dependency pins and the
artifact-hash lock update. Then, on the supported platform, generate a pip report
using only PyPI and the approved pinned closure (no package code is run):

```sh
python -m pip --isolated install --dry-run --ignore-installed --only-binary=:all: \
  --index-url https://pypi.org/simple -r requirements.txt -c requirements-dev.txt \
  --report /tmp/predicate-runtime-report.json
python tools/native_inventory.py --report /tmp/predicate-runtime-report.json
python tools/native_inventory.py --check
```

Generation requires `readelf` from the OS binutils package and network access to
PyPI wheel storage. It verifies each wheel SHA-256 before inspecting ZIP members
and ELF metadata; it does not execute downloaded native code. Repeating generation
with an unchanged approved report is deterministic. Retain the report in the PR's
review evidence and review all inventory changes, including removed components,
new native files, changed banners, and changed ELF dependencies. The checked-in
artifact inventory is the durable result. `--check` is offline: it compares declared
pins/hashes (when supplied) and installed versions/native member hashes. CI fails
on mismatches. Hash locks protect the downloaded wheel; this check also catches an
installed native binary that differs from the reviewed member.

Require `pip check`, the full supported test suite, native compatibility test,
CLI library/A* examples and `python -m linda test -q` for every native dependency
upgrade. Preserve or deliberately revalidate the clipspy fact-release workaround
and private CLIPS API behavior; do not delete it based solely on a version bump.
A source rebuild is a new artifact: record compiler/toolchain, exact source commits,
patches, build inputs, flags, resulting hashes and review evidence before adding it
to the support matrix. No source-build equivalence is assumed for the current wheel.

## Monthly native review and unresolved coverage

Review at least monthly and before any dependency upgrade or public deployment.
Record reviewer, date, artifact hashes, upstream URLs/releases inspected, findings,
triage decisions and next due date in [native-review.json](native-review.json).
The repository maintainer (`Chuck3PointZero`, or a delegated security maintainer)
owns the initial review and follow-ups. Review these primary sources:

- [clipspy releases](https://github.com/noxdafox/clipspy/releases),
  [security/advisories](https://github.com/noxdafox/clipspy/security),
  [issues](https://github.com/noxdafox/clipspy/issues), and
  [the pinned PyPI release](https://pypi.org/project/clipspy/1.0.6/).
- [CLIPS upstream](https://www.clipsrules.net/), its linked
  [downloads](https://sourceforge.net/projects/clipsrules/files/) and
  [tickets](https://sourceforge.net/p/clipsrules/_list/tickets).
- Build sources and release/security information for the other native extensions
  listed in the inventory; identify any bundled parser/FFI/vendor components.

Absence of a matching advisory record is not a clean native scan. Keep coverage
`unknown` until a validated matching process or documented manual assessment
establishes its scope. The initial journal records inventory evidence, not a
completed native vulnerability assessment. Follow up the unknown CLIPS build
inputs and other statically bundled libraries by the next review date. File an
issue for actionable findings, assign an owner and priority, and link the fix or
mitigation evidence. Any accepted exception must identify component/artifact,
reason, compensating controls, accountable maintainer and an expiry no later than
the next monthly review; renewal needs a new recorded decision. Do not silently
carry expired exceptions or describe scanner failures as a clean result.
