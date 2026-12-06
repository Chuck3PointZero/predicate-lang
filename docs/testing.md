# Testing, and what the suite does and doesn't tell you

```sh
python -m pytest tests -q --durations=10      # the whole suite: 1,175 tests, about 3.5 minutes, about 3.3 GB at peak (measured locally)
python -m predicate test PROJECT              # one project's own .pred tests
python tools/plant_bugs.py                    # does the suite notice a planted bug? (manual, not CI)
```

## What runs, and what each part protects

| Part | Size | Protects |
|---|---|---|
| `tests/test_examples.py` | one case per `.pred` test in every example project and `linda/space` (234) | the language and the examples: each rule test is a spec, run on a fresh engine |
| Differential tests (`test_htn_*`, `test_shop3_*`, `test_travel_*`, `test_qbf`, `test_jobshop`) | | planners and solvers against an independent oracle (a Python re-implementation, SHOP3's published answers, brute force), so they can catch what a self-consistent implementation would not. Most of the suite's time is here |
| Language and checker tests (`test_language_*`, `test_diagnostics`, `test_typecheck`, `test_judgment_*`, ...) | | one rule of the spec each: parse, type, lint, the judgment gate |
| Linda tests (`test_linda_*`, `test_websocket_*`) | | the service: operations, fairness, keys, limits, fault recovery |
| `test_judge_worker.py` | 16 | the judgment worker, against fake backends and a fake `laya-serve`. **No test in CI runs a real model**; a real Laya was exercised by hand |
| `test_spec_boundaries.py` | 11 | two spec boundaries nothing else pinned (below) |
| Supply chain: `tools/lock_dependencies.py --check`, `tools/native_inventory.py --check` (the `Supply chain` workflow) and the dependency audit | | the lock files match their inputs, the installed native binaries match the reviewed inventory, and no known-vulnerable pin. They say nothing about the code. They run when a requirements file or their own tooling changes, and weekly: not on every push |

## CI

`tests.yml` (build, `pip check`, the suite, and the CLI smoke runs) runs on pull requests and on pushes to `main`, cancels a superseded pull-request run, and has a 15-minute limit; it takes
about 6 minutes there. It prints the ten slowest tests so a creeping one shows up.

## What planting bugs found

**Two spec boundaries had no test.** `tools/plant_bugs.py` changes one engine behaviour at a time and runs the suite
with `-x`. Three of five planted bugs were caught (Deny no longer beating Escalate; two in the judgment worker). Two
were **not caught by anything**:

- `conf >= threshold` changed to `conf > threshold` (§10.3: `judged` matches when the confidence *meets* the
  threshold). No test used a confidence equal to the threshold.
- the regex operators changed from `fullmatch` to `match` (§3.5: "anchored full-match semantics"), so a pattern
  matched any prefix. No test had a string a pattern matched only in part.

`test_spec_boundaries.py` covers both; each fails on its planted bug.

**Tests with no direct `assert`** (22) were checked and are not empty: each calls a helper that asserts
(`assert_gate`, `check_goal`, `run_project`).

## What this does not show

Five planted bugs is a spot check, not a measure of the suite, and two misses in five is a reason to plant more
(`BUGS` in `tools/plant_bugs.py` is the place). Suite size and a green run were never evidence that the engine is
right. Branch coverage has not been measured.

## Supply-chain checks

They do not run on every push (the lock check resolves against PyPI and the audit needs the network, so either could
fail for reasons unrelated to a change). They live in `supply-chain.yml` and `dependency-audit.yml`, which run when a
`requirements*.txt`, `requirements/*.in`, `docs/security/native-*.json` or the tooling that checks them changes, weekly
(Mondays), and on demand. `pip check` stays in `tests.yml`: it is offline and takes a second. A red `tests` run
means the code.

One consequence to know: a change that breaks only the lock or the audit, without touching those files, is found by the
weekly run and not at the time of the change.

The native-inventory check compares installed wheel binaries to a committed list, but the install is already
`--require-hashes`, which fixes the wheel's bytes, so it can only fail if the list drifts from the lock: a documentation
check. It is kept, off the hot path.

## Judgment calls left to the owner

- **Slow tests** (`test_typed_slot_reads` 16 s, `test_shop3_blocks` 30 s, `test_intern` 10 s): worth a look at whether
  smaller parameters would still catch the same bugs.
