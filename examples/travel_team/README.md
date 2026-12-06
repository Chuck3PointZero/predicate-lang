# Travel team: planning over Linda

Step 3 of the script planner ([`script_planner`](../script_planner/), [`travel_planner`](../travel_planner/)).
Here the planner executes nothing itself. It is one `.pred` agent that writes each trip's next step into
a Linda space as a **task** tuple; a pool of **worker** agents compete to take tasks, carry them out, and put
**result** tuples back; the planner takes the results and advances, or replans when a step fails or a script is
cancelled. Every agent is its own `.pred` engine and they communicate only through the space.

```bash
python examples/travel_team/host/travel_team_run.py --money                       # one trip, no faults
python examples/travel_team/host/travel_team_run.py --money --fail flight_aptE_aptW:fly
python examples/travel_team/host/travel_team_run.py --money --disrupt 5:flight_aptE_aptW
python -m predicate test examples/travel_team/planner
python -m predicate test examples/travel_team/worker
python -m pytest tests/test_travel_team.py
```

## The protocol

| Tuple | Written by | Meaning |
|---|---|---|
| `("task", goal, seq, epoch, script, action, object)` | planner only (`claim`ed type) | do this step |
| `("result", goal, seq, epoch, ok, worker)` | workers | the outcome, `ok` 1 or 0 |
| `("disruption", script)` | anyone (an ops desk) | this script is unavailable |

| Who | Linda operations |
|---|---|
| Planner | `claim` the task type; `out` tasks; one standing `in` for results; an `event` subscription to disruptions; `inp` to take back a task |
| Worker | one standing `in` for tasks; `out` results |

`claim` means no worker can forge a task. `in` is atomic, so each task goes to exactly one worker. A subscription
delivers *copies*, so disruption announcements stay visible to anyone else listening. `inp` is the arbiter
between the planner and a worker reaching for the same task.

The planner project is the [travel planner](../travel_planner/)'s rules **byte for byte** (`vocab.pred`, `plan.pred`,
`network.pred`) plus [`plan.link.pred`](planner/rules/plan.link.pred), which joins module `plan` by its file name. A
test fails if the copies drift.

## Replanning at a safe point

A step that **fails** abandons its leg, so the trip replans at once. A **cancellation** is different: it can arrive
while the traveller is on the very bus that was cancelled, or while a worker already holds a task. Abandoning
mid-leg corrupts the world (the planner thinks the traveller is still at the origin, so it plans a walk to a
station they are already standing in). The planner therefore *flags* every trip whose plan uses the script
(`flag_for_replan`) and replans each only when it is safe:

- **`Hold`**: a task of the trip is out in the space, a result is being recorded (`Settling`), a leg is part-way
  through, or a finished leg's effects have not reached the world. No replan.
- **`Frozen`**: a leg that has not started is not started.
- **Take it back**: a task still in the space is withdrawn with `inp`. If the planner gets the tuple, no worker had
  it and the trip replans now. If the answer is `none`, a worker has it: wait for the result, then replan at the
  leg boundary.

So a cancellation costs nothing if it arrives before the work starts, and a leg already under way is finished.

## What running it found

None of these showed up in the rule tests; each came from running the agents together.

1. **A logically supported report was withdrawn by its own rule.** The rule that turned a result into a report
   retracted the reply and marker it was supported by, so truth maintenance erased the report before it was used,
   and the trip never advanced (a livelock). The report is `keep`.
2. **Every step was written twice.** Clearing the marker and recording the report happen in one step, but the plan
   advances in another, so the same step was posted again in between. Posting now waits for the report to settle.
3. **A cancellation race corrupted the trip.** Cancelling the bus at round 2 or 3 produced both a bus ride and a
   walk (cost 155, disconnected). The first fix (hold while a task is out) still leaked in the gap between two
   rules of equal priority, and again at the end of a leg; the hold had to be made continuous across the planner's
   own bookkeeping. A sweep over every cancellation round now guards it, and removing the holds fails round 3.
4. **My own verifier was wrong**: it concatenated per-worker logs and lost the order of steps. The check is now one
   host-side timeline.

## Validation

[`tests/test_travel_team.py`](../../tests/test_travel_team.py) checks the runs from the workers' records and the
network, never from the planner's beliefs: the legs the traveller actually completed must form a connected chain
from the origin, and without faults the cost must equal Dijkstra's.

- one trip: 4 legs, cost 143, 13 steps each written, executed and answered exactly once, nothing left in the space
- a failed flight step: replanned through the space to the coach, cost 158
- a cancellation at **every** round from 1 to 10: always connected and arrived, no step executed twice
- workers off duty so the task is still in the space: taken back with `inp`, the cancelled bus is never ridden
- a flight cancelled while the traveller is on the bus: the bus is finished, then the coach
- a forged task is refused; an unreachable destination is reported, not attempted
- many travellers sharing a worker pool: every trip arrives at exactly Dijkstra's cost; random failed legs never
  strand or corrupt a trip

| Places | Legs | Travellers | Workers | Rounds | Space ops | Planner firings | Time |
|---|---|---|---|---|---|---|---|
| 30 | 118 | 5 | 3 | 13 | 46 | 1,725 | 0.3 s |
| 60 | 237 | 12 | 4 | 66 | 207 | 10,150 | 1.9 s |
| 100 | 397 | 20 | 6 | 125 | 305 | 30,398 | 6.3 s |

## Limits

- **A worker that dies holding a task stalls its trip.** There are no leases or timeouts, so a lost task is never
  noticed. (A worker that never starts is fine: another takes the task.)
- One planner, and one outstanding task per trip. The clock is logical, so a run is exactly reproducible but
  nothing here has been run over a real network.
- Workers are interchangeable; there are no skills, capacities, or travel time.
- A cancellation that arrives after a leg has begun does not change that leg, only what follows.
- The planner's other limits are the [travel planner's](../travel_planner/README.md#limits).

## Next

The [`schank`](../schank/) understander can subscribe to the same space and watch tasks and results for deviations
from the plan, which is the monitor this design leaves room for.
