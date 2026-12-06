# The `.pred` compiler (Python target, CLIPS-backed)

`predicate/` compiles a `.pred` project into one Python module that drives
[CLIPS](https://www.clipsrules.net/) through [clipspy](https://github.com/noxdafox/clipspy).
CLIPS does what it is good at — Rete matching, the agenda, refraction, salience, the focus
stack, and truth maintenance — and Python does everything the language defines on top.

```
python -m predicate check  <project>     # parse + check, report diagnostics
python -m predicate build  <project>     # write <project>/.predicate/build/python/predicate_gen/
python -m predicate test   <project>     # run every `test` and `test pred` block
python -m predicate run    <project> --facts file.facts [--trace]
python -m pytest tests                   # all examples + checker tests
```

A project is a directory with `predicate.toml` and `.pred` files (conventionally under
`rules/`), Python extensions under `ext/`, and calibration files under `cal/`.

```toml
[project]
name = "astar"

[engine]
focus = ["parse", "search", "report"]   # focus sequence pushed for every run / hook
budget = 200000                         # firing budget per run
```

## Pipeline

| Stage | File | What it does |
|---|---|---|
| Lexer | `predicate/lexer.py` | Tokens; newlines are whitespace inside `()` and `[]` (spec §3.1); `##` doc comments |
| Parser | `predicate/parser.py` | Hand-written recursive descent over the spec §4 grammar |
| Checker + codegen | `predicate/compiler.py` | Symbol tables, visibility (`use`), name/slot/arity checks, binding order, judgment gate, lints; emits Python |
| Type checker | `predicate/typecheck.py` | Gradual expression typing over declared slot, parameter, and constant types (spec §5.1) |
| Runtime | `predicate/runtime/engine.py` | Builds the CLIPS environment, runs the cycle, applies actions, computes verdicts |
| Values | `predicate/runtime/values.py` | Encoding of `.pred` values into CLIPS slots |
| Operators | `predicate/runtime/ops.py` | `under`, `matches`, `capture`, built-ins |
| Tests | `predicate/runtime/testing.py` | The `test` statement semantics (spec §11) |

## Lowering

### Templates and modules

Every template becomes a `deftemplate` in CLIPS `MAIN`, which exports everything; every
`.pred` module becomes a CLIPS `defmodule pm_<name>` importing `MAIN`. Standard
templates (`Deny`, `Judgment`, …) are always present. Decision templates get one hidden
slot, `pred_shadow`, for `@shadow`.

### Values

| `.pred` value | CLIPS slot value |
|---|---|
| `int`, `float`, `str` (incl. `path`) | native INTEGER, FLOAT, STRING |
| `bool`, `none` | symbols `TRUE` / `FALSE`, `nil` |
| lists, maps, globs, regexes | interned symbol `pv_<n>` (canonical, so equality joins are value equality) |
| fact references (`event: e`) | symbol `pf_<fact-index>` |

The intern table is shared by every engine in the process. Between firings, once it has
doubled since the last sweep, values that no existing fact of any live engine refers to
are dropped; `pv_` numbers are never reused, so a swept value interned again gets a new name.

### Rules

```pred
rule no_generated_edits @id(R2)
  salience guard
when
  e = ProposedEdit(path: p & under GENERATED_DIR)
then
  assert Deny(event: e, rule: "R2", why: "{p} is produced by the codegen pipeline")
end
```

becomes

```clips
(defrule pm_guard::no_generated_edits (declare (salience 100))
  (logical ?f_e <- (ProposedEdit (path ?v_p&:(pred_test 4 ?v_p))))
  => (pred_fire 7 ?f_e ?v_p))
```

```python
EXPRS[4] = lambda v_p: _o.under(v_p, C_GENERATED_DIR)
def _rhs_7(f_e, v_p):
    return [('assert', 'Deny', {'event': f_e, 'rule': 'R2', 'why': _o.fmt(v_p, ' is produced …')}, False)]
```

* The whole LHS is wrapped in `(logical …)`: **logical support by default** is CLIPS truth
  maintenance.
* First occurrence of a name binds (`?v_p`); later occurrences join; a name that is a
  `const` is a constant test (spec §6.3).
* **Native tests.** Comparisons and `+ - *` over operands whose types are statically known
  (typed `int`/`float`/`str`/`path` template slots, literals, literal constants) compile to
  native CLIPS (`(< ?v_b ?v_best)`, `(eq ?v_x "a")`). Everything else is a call to a
  generated pure Python lambda through `pred_test <n>`. On the TSP example this was the
  difference between 93 s and 5 s; the runtime type-checks slot values on assert so the
  native tests never see a wrong type.
* `not`, `exists`, `forall` map to the CLIPS CEs of the same name; `any { } or { }` is
  expanded into one CLIPS rule per branch (spec §6.2); `let` is a named pure expression,
  inlined where used in conditions. The `then` block computes it at most once, on first
  use (a lazy memo), so a `let` used six times in the actions is not evaluated six times
  (the job-shop agents spent most of their time on exactly that before this change).
* `judged j(about: k) == a` becomes a `Judgment` pattern plus `(pred_thresh "j" ?c)`, which
  compares against the threshold from the judgment's calibration file.
* The `then` block is a **pure function returning a list of actions** (`for` and `if` are
  comprehensions and conditionals inside it).

### Applying actions

CLIPS attaches logical support to *every* fact asserted while a rule's RHS runs, including
facts asserted from Python callbacks. So the runtime applies actions in two groups:

1. inside the firing: logical `assert`s (they get the rule's support, as the spec requires);
2. right after the firing: `assert … keep`, `retract`, `modify`, `focus`, `ask`, `halt`,
   in source order (so `keep` facts are unconditional and a modified fact does not acquire
   support from the modifying rule).

### The cycle

The runtime runs CLIPS one firing at a time (`run(1)`):

* **Per-module strategies.** CLIPS has one global strategy; before each firing the runtime
  sets it from the focused module (`recency`→depth, `breadth`→breadth, `means_ends`→mea,
  `specificity`→complexity, `lex`→lex).
* **Focus stack repair.** CLIPS pops modules whose agendas are empty immediately after a
  firing — before the deferred actions above have run. The runtime mirrors the focus stack
  and restores the popped modules (keeping anything auto-focus pushed on top).
* **Firing budget**, `halt`, judgment processing (with a pluggable backend), and verdicts.

### A clipspy bug the runtime works around

clipspy 1.0.6's `Fact.__del__` calls `ReleaseFact(env, fact)`, but the bundled CLIPS 6.4.2
declares `ReleaseFact(fact)`. cffi raises `TypeError`, which `__del__` swallows, so **no
Python fact handle is ever released**. Every retracted fact that Python touched (every
fact passed to a rule callback, every fact asserted from Python) stays on CLIPS's garbage
list, and every later CLIPS evaluation walks that list. Long runs slow down quadratically:
a 22-city TSP took 533 s; with the fix it takes about 40 s, at a flat ~3 s per 10,000
firings. `predicate/runtime/engine.py` patches `Fact.__del__` at import when the installed
signature takes one argument.

## Deviations from the spec

| Spec | This implementation |
|---|---|
| §12.2 stable tie-break: declaration order, then fact IDs | CLIPS's own tie-break within a strategy. Still deterministic for the same inputs in the same order, but not declaration order. |
| §13.2 verdict from "decisions whose `event` is the triggering event" | All non-shadow decisions present at quiescence. Decisions are logically supported by events, which are retracted after every hook, so in practice these coincide. |
| §8.3 extern purity: static check + sandboxed double call | Not enforced; `predicate.ffi.pure_fn` / `pure_pred` only record intent. Signatures (arity) are checked (`P0502`). |
| §15 formatter, §19 language server | Not part of this compiler. |
| §14.2 conflict check (item 12) | Not implemented. |
| `use m as x` | Rejected (`P0104`, an implementation limit, not a language code). |
| `scope` option | Ignored with warning `L0901` (implementation limit). |
| Built-in functions (§8.1) | `len capture min max sum abs lower upper starts_with ends_with coalesce defined sorted reverse str range slice`, plus `any`/`all`/`count` comprehensions. |
| Tuples vs lists | Both are Python tuples at run time. The static type checker (`predicate/typecheck.py`) rejects mixing them wherever types are known; a value of undeclared type (a standard-template slot, an untyped host value) can still carry either. Template slots typed `tuple[…]` or `list[…]` are checked statically, not on assert. |
| Undefined values | Missing keys or indexes, `none` operands, and failed `capture` are *undefined*: the test is false / the then-block is skipped, and a notice is recorded. Generated partial-value operations explicitly raise `Undefined`. Unexpected Python exceptions, including errors in externs, fail execution and cannot produce a successful verdict. |

## Examples

| Example | What it exercises | Tests |
|---|---|---|
| `astar` | A* on an 8-connected grid: open/closed nodes, relaxation, min-f selection by negation, path reconstruction by `modify`, `any … or`, extern map parsing and rendering | 9 |
| `map_coloring` | Three-colouring by chronological backtracking where **truth maintenance is the undo**: domains are logical consequences of decisions; `forall`, nested `not`, `halt` | 4 |
| `agent_guard` | The spec's Appendix A: hooks and verdicts, ownership, obligations, procedures as `Phase` facts, approvals withdrawing reviews, judgments with calibration thresholds, extern shell parsing | 18 |
| `project_schedule` | Critical Path Method: monotone forward/backward passes by `modify`, slack, critical path, cycle detection at quiescence, calendar dates via `datetime` | 6 |
| `monkey_bananas` | Means-ends planning (the `means_ends` strategy): goal facts, subgoaling, world state, locked chests, stuck detection | 5 |
| `tsp` | Exact travelling salesman: nearest neighbour (joins + negation), 2-opt local search, depth-first branch and bound with an MST lower bound; each phase a module sequenced by the focus stack | 8 |

## TSP benchmark

Random cities on a 100×100 grid, exact optimum proved by the `tsp` example (depth-first
branch and bound; "nodes" = partial tours expanded). One machine, single thread.

| Cities | Optimal cost | Nodes | Firings | Time |
|---|---|---|---|---|
| 10 | 303 | — | — | < 0.1 s (matches brute force) |
| 15 | 365 | 6,984 | 13,999 | 2.6 s |
| 20 | 399 | 2,653 | 5,360 | 1.6 s |
| 22 | 369 | 66,743 | 133,559 | 42 s |
| 25 | 413 | 76,602 | 153,393 | 68 s |
| 25 | 380 | 728,441 | 1,456,925 | 634 s |
| 30 | 461 | 57,844 | 115,863 | 61 s |

Engine throughput is flat at roughly 0.4 ms per firing (most of it computing bounds in
Python); difficulty is set by how tight the MST bound is on an instance, not by size alone.

Judgment restrictions also follow cross-rule template dependencies, including
mutations and logical support. See [the influence analysis](judgment-influence.md)
for conservative rejection rules and host/extern contract limits.

For `any/or`, both the local judgment lint and transitive influence graph retain
every possible template of a bound variable. Retract/modify effects apply to
their union, including indirect decision support; changing branch order cannot
hide a forbidden mutation. Nested alternatives are expanded recursively before
lowering. This analysis is deliberately conservative across alternatives.

## Equality across matching paths

Numeric equality uses exact Python int/float comparison, so `1` equals `1.0`
but `9007199254740993` does not equal `9007199254740992.0`. A float slot may
hold an integer without rounding it to double. Mixed/float joins and numeric
literal tests use that same comparison rather than CLIPS type-strict joins or
lossy mixed-number coercion. Integer-only equality joins remain native and
indexed. Compound value interning follows the same numeric equality, and bool
remains distinct from int, including inside collections.

Declared container slots have one read contract: direct rule bindings, whole-fact
fields, host `FactView` reads and lazy `FactRef` reads normalize numeric elements
to their declared types. The compiler emits a shared normalization specification
for lists, tuples and maps (including map keys and nested containers). Integral
floats read as `int` elements; integer elements read as `float` where declared.
Optional `none` and booleans retain their identities. Untyped values retain their
stored representation. Normalization does not rewrite the process-wide intern
store or change numeric equality, so the result is independent of interning order
and values interned by another engine. Scalar native slots retain the behavior
above; this is a representation boundary, not extra validation of host inputs.

## Runtime retention

Keyed modifications validate and encode changes before touching indexes and read
old keys from the current native fact, rather than a potentially stale view.
Native modification and key-index reconciliation form one mutation boundary:
callbacks may read facts but cannot reenter host assertion/modification/retraction
during rematching. Python externs must remain pure. On native failure the index
describes the actual surviving fact; this is not rollback of arbitrary native
side effects. Hook failures retain the existing containment/recovery contract.

Host fact mutation validates engine-qualified identity before interpreting a
numeric fact ID. Foreign and unowned handles are rejected; a view's template
must match the live target. Same-engine dead handles retain harmless retraction
and noticed/no-op modification behavior. These checks cover rule-action mutation
as well as direct host calls; engine-qualified storage alone is insufficient.

`Engine(..., trace_limit=10000)` retains the latest 10,000 firing references.
Use `trace_limit=0` to disable retained tracing or `None` to request a complete
trace. `watch` only controls printing. Each `RunResult.fired` still contains every
firing in that run. Long-lived Linda spaces disable retained traces by default.
Retracted fact handles are swept using a cumulative firing budget across runs,
so repeated short hooks also release their dead handles.


## CLI completion contract

`predicate run --json` reports `status`, `quiescent`, `budget_hit`, `halted`,
`fired`, and the current output facts. Status is `quiescent`, `budget_stopped`,
`halted`, or `stopped` (a reserved fallback for another incomplete outcome).
An intentional `halt` is a distinct program outcome, not a runtime error.

The default command retains exit 0 for a successful bounded or intentionally
halted run, as well as a quiescent one. Automation that requires a complete run
must use `--require-quiescent`: it exits 0 only for quiescence and exits 2 for
budget stops and intentional halts. Build/runtime errors remain nonzero errors
with diagnostics on stderr; they do not produce a successful completion report.
This option is independent of `--strict`, which rejects compiler warnings.

```sh
python -m predicate run examples/astar --require-quiescent --json \
  --facts examples/astar/data/maze.facts -q
```

Partial outputs are printed before exit 2 for diagnosis. They are not rolled back
or a claim of completed computation. CI requires quiescence for the library and
A* smoke runs. Embedded `Engine.run()` remains bounded and resumable with its
existing `RunResult`; CLI strictness does not change Linda failure containment.
