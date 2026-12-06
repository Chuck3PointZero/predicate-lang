# Schank scripts in Predicate (`.pred`)

This is an implementation of Schank & Abelson's (1977) *scripts* in the Predicate rule language.
**Status: compiles with 0 warnings and passes its 14 rule tests**, which also run in the repository suite (`tests/test_examples.py`). The first version of this example was written against the spec without a compiler; validating it found two real defects (below) and corrected several claims in this README.

```bash
python -m predicate check examples/schank
python -m predicate test  examples/schank
```

This is a **story-understanding** example (apply a script to observed events, infer what was skipped, flag expectation failures), not a planner. It has no goals and proposes no actions; see "What's covered". For means-ends planning see [`monkey_bananas`](../monkey_bananas/).

## Layout

| File | Module | Role |
|---|---|---|
| `rules/vocab.pred` | `vocab` | Templates for script definitions, the story input, per-instance state, and conclusions |
| `rules/sense.pred` | `sense` | Script application: header activation, track selection, placing actions in scenes, role and prop binding |
| `rules/guard.pred` | `guard` | Expectation failures: missing precondition, out-of-order action, unexpected action (distraction) |
| `rules/procedure.pred` | `procedure` | Scene advancement over the `Phase` fact, and script completion |
| `rules/decide.pred` | `decide` | Gap-filling inference, assumed entry conditions, concluded results |
| `rules/judge.pred` | `judge` | Optional advisory judgment: "was the missing step just not mentioned?" |
| `scripts/restaurant.pred` | `restaurant` | $RESTAURANT content (facts only), with `table_service` and `fast_food` tracks |
| `scripts/bus.pred` | `bus` | $BUS content (facts only): the same machinery running a second script |
| `scripts/*.test.pred` | (content module) | Rule tests (§11) |

The machinery is generic: no rule names a script. A script is pure data in `facts` blocks, so adding $DOCTOR means adding a new file with no new rules.

## How scripts map to `.pred` constructs

| Schank | `.pred` |
|---|---|
| Script, track | `Script` and `TrackCue` facts; the instance's track lives on `Instance.track` |
| Header (what invokes a script) | `Header` facts; `sense.activate_script` creates `Instance` + `Phase` + the main `RoleBinding` (`keep`) |
| Scene | `Scene` facts (with an order), plus a `SceneAction` per action; the current scene is the `Phase` fact (§9.4) |
| Roles, props | `RoleDef`/`PropDef` facts; bound per story to `RoleBinding`/`PropBinding` (keyed and `keep`) |
| Entry conditions, results | `EntryCond` → `Assumed` (logical); `Result` → `Concluded` once the instance completes (logical) |
| Expectations | Guard rules → a durable `Deviation` (`keep`) plus a `Warn` about the sentence (or a `Note` for distractions) |
| Default inference | `decide.infer_skipped_scene` → an `Inferred` fact, **logically supported**, with `evidence_scene` and `because` |
| Fuzzy gap-filling | The `omitted_not_failed` judgment can only add `Advice`; it never retracts a `Deviation` (P0410) |

Input is one `Observed(story, actor, action, object)` event per sentence, already parsed. This code does no natural-language parsing.
Here's Schank's example as the test runs it: *go restaurant → order lobster → pay check → leave*. The rules infer `Inferred(scene: "eating", action: "eat", evidence_scene: "exiting")`.
Because the inference is logical rather than `keep`, stating the scene later withdraws it through truth maintenance. One test checks exactly that.

## What's covered

- Covered: scripts, headers, scenes, tracks, roles, props, entry conditions, results, default inference of skipped scenes, and three kinds of expectation failure: obstacle/precondition, out of order, and distraction.
- Future work:
  - **Plans and goals**: goal facts, plus plan rules that choose a script when a goal is active.
  - **MOPs**: scenes shared across scripts, which needs scene facts that several scripts reference, and nested instances.
  - **Conceptual Dependency primitives** (ATRANS, INGEST, PTRANS).
  - **Recovery behaviors** for failures, such as complaining or leaving without eating.

## Design choices worth knowing

- **Strict enablement vs. inference.** `Requires(leave needs pay)` is strict, so "ordered … left" is a deviation, not an inferred payment. A softer reading is left to the advisory judgment. Schank's own system would usually infer the payment. Which reading is right depends on the domain, so it's data rather than code.
- **No `auto_focus` on `guard`.** Guard rules read facts that `sense` derives, so they must run after `sense`. The default focus sequence already guarantees that order.
- **Warn, not Deny.** Story understanding isn't a permission request. Verdicts are kept only because `hook` computes one.

## What validation found

Defects fixed in the example:

1. **A `Warn` disappeared on the sentence that completed the script.** `leave` is both the completing action and the one missing its precondition (`pay`). `procedure.complete_script` modifies the `Instance` in the same run, so truth maintenance withdrew the `Warn` (which was supported by that `Instance`) before the verdict was read at quiescence. `Deviation` survived because it is `keep`, so the failure was recorded but the verdict said `allow`. The `Warn` is now derived from the durable `Deviation` and the event (`guard.warn_missing_precondition`).
2. **Actions on the wrong track vanished.** The distraction check ignored tracks, so `take_order` on the fast-food track counted as "predicted" yet was never recorded. It is now a track-aware `unexpected` deviation.

Not fixed, by design (limits of the example):

- **Roles are bound, not enforced.** The first actor to perform a role's action fills it; nothing flags a second actor, or one actor filling two roles (a customer who also serves).
- **One episode per story ID.** Once an instance completes, later sentences with that story ID, including a second header, are ignored. Use a new story ID per episode.
- Strict enablement is limited to `Requires` facts; there is no recovery behavior.

## Language review

Checked against the compiler, not just the spec:

| Question | Finding |
|---|---|
| Does the language need to change for this example? | No. Everything here is expressible today. |
| Decision lifetime (defect 1) | **A real gap.** A decision is logically supported by the state around its event, the verdict is read at quiescence, and any rule that modifies that state in the same hook silently erases the decision. Spec principle 6 says rule order does not change the verdict; here it does. `keep` on decisions is flagged by `L0301`. The cheapest extension is a lint that flags a decision whose supporting facts are modified or retracted by a lower-band rule in the same hook. The check currently reports nothing for this program. |
| "Field access in slot tests needs `==`" | Already diagnosed: `P0107` with the hint `slot: == sd…`. No change needed. |
| "Keyed assert needs a guard" | Re-asserting a key with identical values is idempotent; only a different value errors. In `bind_role` the guard is the intended "first filler wins". No change needed. |
| Aggregate `max` over matching facts | Aggregates (`any`, `all`, `count`) exist for expressions only. `not Occurred(order: > k)` works and is cheap here. Worth revisiting for a planner, which needs the earliest unsatisfied step. |
| Structured values (CD acts, nested instances) | Needed only for MOPs and Conceptual Dependency, which this example does not attempt. |
| Permission-shaped decisions; no static fact category; `about` as a single string; test-file modules; focus layout | Real but cosmetic. `Deviation` plus `Advice` is an adequate workaround, and the key function covers composite subjects. |
