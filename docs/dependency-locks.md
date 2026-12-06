# Dependency lock maintenance

The three `requirements*.txt` locks cover runtime, contributor/test, and isolated
scanner environments. Each contains its complete closure. The supported install
target is CPython 3.12 on glibc Linux x86_64, validated on Ubuntu 24.04. Each pin
allows one selected PyPI wheel and its SHA-256; source distributions and local
source builds are excluded. Other platforms require their own reviewed locks.

Inputs in `requirements/*.in` pin every direct and transitive dependency. Change
pins deliberately in those files, retaining matching runtime pins in the dev
input. To discover a changed dependency closure, use a disposable environment
and pip's `--dry-run --ignore-installed --only-binary=:all: --report report.json`;
review and pin every added package before generating locks. Never silently let
unbounded transitive versions become the maintained input.

On the supported platform run:

```sh
python tools/lock_dependencies.py
python tools/lock_dependencies.py --check
python3.12 -m venv /tmp/predicate-review-dev
/tmp/predicate-review-dev/bin/python -m pip install --require-hashes -r requirements-dev.txt
/tmp/predicate-review-dev/bin/python -m pip check
/tmp/predicate-review-dev/bin/python -m pytest tests -q
python3.12 -m venv /tmp/predicate-review-audit
/tmp/predicate-review-audit/bin/python -m pip install --require-hashes -r requirements-audit.txt
/tmp/predicate-review-audit/bin/python tools/audit_dependencies.py
```

The generator disables ambient pip index configuration, resolves only from
`https://pypi.org/simple`, and rejects non-PyPI or non-wheel artifacts. Unchanged
pins on the supported platform produce the same lock content. Review all new
package names, versions, wheel choices and hashes; do not automatically accept a
changed hash for an unchanged version. Preserve the previous lock for comparison.
Also run the documented CLI/Linda examples and native compatibility test when
updating runtime dependencies. Scanner updates have a separate reviewed closure.

A mismatched artifact or omitted transitive pin causes hash-enforced installation
to fail. Never bypass it using `--no-deps` or disable hashes to make CI pass.
The bootstrap Python/pip and OS image remain trusted toolchain inputs outside
these application locks. Hash verification cannot establish upstream safety or
complete native-library advisory coverage. See [pip's secure installation
model](https://pip.pypa.io/en/stable/topics/secure-installs/).
