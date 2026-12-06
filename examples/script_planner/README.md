# Script planner

A goal-driven planner whose plan library is a set of **scripts** in the Schank & Abelson sense:
stereotyped sequences of steps with entry conditions and results. Give it a goal such as *fed*
and it selects the cheapest script that can reach it, offers the earliest unfinished step as the
next action, advances as the host reports outcomes, and **replans** when a step fails.

It is the planning counterpart of [`schank`](../schank/), which *understands* stories with the
same kind of script knowledge. This one is step 1 of a larger plan (see "Next").

```bash
python -m predicate check examples/script_planner
python -m predicate test  examples/script_planner
```

The tests also run in the repository suite (`tests/test_examples.py`).

## How it works

| Concept | `.pred` |
|---|---|
| Plan library | `Script`, `EntryCond`, `Step` (ordered by `seq`), `Result` facts in `scripts/library.pred` |
| World | `Holds(cond)` facts, supplied by the host and extended when a plan completes |
| Goal | `Goal(id, agent, cond)` |
| Why a script can't be used | `Blocked(goal, script, why)` — a missing entry condition, or an earlier failure |
| Choice | `Candidate` for every unblocked script that yields the goal; `select_script` takes the cheapest, ties broken by script name |
| The plan | `Plan(goal, script, status)`, one per goal (`keep`) |
| What to do now | `Next(goal, seq, action, role, object)`: the **earliest pending step** |
| Progress | The host sends `Reported(goal, action, ok)`; a matching report asserts `Done(goal, script, seq)` |
| Failure | `ok: false` asserts `Excluded(goal, script)`, drops the plan, and a new script is chosen; progress restarts because `Done` is scoped by script |
| Completion | No pending steps: the plan is `complete`, the script's results are added to `Holds`, `Achieved` is reported |
| Nothing works | `NoPlan(goal, cond)` |

Derived facts (`Blocked`, `Candidate`, `Pending`, `Next`, `NoPlan`) are logical, so they follow the
world and the plan automatically. Choices and progress (`Plan`, `Done`, `Excluded`) are `keep`.
Everything is one module whose rules are ordered by salience band (derive, then act, then report),
so a choice always sees settled derived state. Splitting derivation and action into separate focus
modules does not work here: a module that has finished is not revisited when the other changes state.

The library has three ways to be fed (`cook_at_home` at 10, `order_takeout` at 15, `restaurant` at 20),
with different entry conditions, so which one wins depends on the world.

## What validation found

- **An event outlives its handling.** A report stays visible for the whole run. After `step_failed`
  dropped the takeout plan and a new plan was chosen, the same report matched again and failed the
  *new* plan too; likewise a report could advance two consecutive steps with the same action name.
  The handling rules now consume the event with `retract e`. The spec says the host retracts events;
  it does not mention rules doing so, though it works and is tested. Three tests fail without it.
- Choosing the earliest pending step is a `not Pending(goal: g, seq: < k)` negation. It is cheap for
  plans of a few steps; see the scaling note under "Next".

## Limits

- One actor per goal, and `role` is carried but not enforced.
- A step either succeeds or the whole script is abandoned. There is no repair within a script, and a
  failed script is never retried for that goal.
- Costs are per script, not per step, and entry conditions are plain facts. No numeric resources.
- Goals do not interact: two goals may choose the same script instance without conflict.

## Next

1. ~~**Travel.**~~ Done in [`travel_planner`](../travel_planner/): a script's need becomes a subgoal,
   the cheapest chain is found by relaxation, and a failure replans the whole trip.
2. ~~**Linda.**~~ Done in [`travel_team`](../travel_team/): the planner writes `Next` as task tuples, workers take
   them and report back, and failures and cancellations replan at a safe point.
3. **Monitor.** Run the [`schank`](../schank/) understander over the executors' event stream to flag
   deviations from the plan.
