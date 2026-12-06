# Travel planner

Step 2 of the script planner ([`script_planner`](../script_planner/)). A trip is a chain of **legs**,
and every leg is a Schank-style script: it needs you at the origin, has steps (board, ride, alight),
and puts you at the destination. Needing to be at the origin is itself a goal, so selecting a leg
posts a subgoal, and a trip becomes a tree of plans. The planner picks the cheapest *chain*, not the
cheapest first leg, executes it step by step, and replans from wherever the traveller now is when
something fails.

```bash
python -m predicate check examples/travel_planner
python -m predicate test  examples/travel_planner
```

## How it works

| Concept | `.pred` |
|---|---|
| A leg | `Script` (cost, `clears` the origin) + `Needs` (origin, a subgoal) + `Result` (destination) + `Step`s |
| Must simply hold | `EntryCond` ("has money"): checked, never planned for |
| Cheapest way to be somewhere | `Cost(root, epoch, cond, cost, via)`: seeded at 0 from `Holds`, improved in place by `relax_new`/`relax_improve` until no chain is cheaper (Bellman-Ford with positive costs, so it terminates) |
| Choice | `select_script` takes the `via` script of the goal's condition |
| Subgoals | `expand_subgoal` posts `Goal(id: "<parent>/<cond>")` for each unmet `Needs` |
| What to do now | `Next(root, goal, ...)`: the earliest pending step of the plan whose subgoals are done; only the innermost, ready leg offers one |
| Progress | `Reported` events mark steps `Done`; a finished plan applies its effects once (`Applied`): the destination now holds, the origin is cleared |
| Failure | `ok: false` makes the script `Unavailable` and starts a new **epoch** for that trip, retiring its old plans, costs, subgoals and progress; the trip is replanned from the traveller's current position |
| Cancellation | An `Unavailable` fact from outside flags every trip whose plan uses the script (`Flagged`); each replans like a failure once no `Hold` defers it |
| No route | `NoPlan` |

Why epochs: costs are `keep` facts (relaxation needs `modify`, which a logically supported fact cannot
do), so they cannot withdraw themselves when the world changes. Tagging them, and the plan tree, with
an epoch lets one `modify` of `Epoch` retire a whole generation at once.

## Validation

The tests (`rules/plan.test.pred`) check hand-computed optima on a nine-leg network: 143 with money
(bus, train, flight, train), 158 without (the coach), 147 when the bus is cancelled, a 130 coach from
the airport when the flight is cancelled mid-trip, plus no-route, already-there, independent
travellers, and event consumption. Mutation checks: removing relaxation improvement, event consumption,
or the epoch cleanup each breaks tests.

[`tests/test_travel_planner.py`](../../tests/test_travel_planner.py) checks the planner against an
independent oracle on random networks. Dijkstra gives the true cheapest cost; the planner's cost must
equal it, its plan tree must be a connected chain from origin to destination summing to that cost, and
after the first leg of the route fails the replanned cost must equal Dijkstra on the network without
that leg.

Measured on random networks (ring plus shortcuts), one traveller, all costs equal to Dijkstra's:

| Places | Legs | Firings | Time |
|---|---|---|---|
| 80 | 320 | 981 | 0.24 s |
| 400 | 3,189 | 9,333 | 2.1 s |
| 800 | 4,795 | 20,359 | 4.7 s |
| 1,500 | 11,987 | 50,741 | 14.6 s |

That is about 0.3 ms per firing, the same as the TSP benchmark. The relaxation does far less work than
exact TSP, because shortest path is polynomial; what this scale shows is the engine and the rule design
holding up, not that the problem is NP-hard.

## Limits

- **One subgoal per script.** Cost is the sum along a chain; a script with two `Needs` would not be
  costed correctly. A second precondition must be an `EntryCond` (it holds or the script is unusable).
  The [HTN planner](../htn_planner/) lifts this: a method has any number of ordered subtasks. For trips with a budget, a
  pass, or a passport, see [`htn_travel`](../htn_travel/).
- **Replans can abandon work.** `Unavailable` flags every trip whose plan uses the script, and a flagged trip
  replans as soon as nothing holds it (`Hold`). Here nothing does, so a cancellation mid-leg replans at once; the
  [travel team](../travel_team/) asserts `Hold` so replans wait for a safe point.
- **The world is read at (re)planning time.** A new `Holds` fact arriving mid-trip does not trigger a
  replan; only a failure does.
- A script's `clears` condition must hold when its plan completes (the subgoal guarantees this for
  legs). Costs are fixed per leg: no time windows, resources, or round trips with state.
- Ties between equally cheap routes are broken arbitrarily.

## Language review

The language was enough. Three places where it took effort:

- **A `min` over matching facts.** Cheapest-cost-so-far is emulated with `modify` in a loop. It works and
  is cheap here, but an aggregate conditional element would say it directly.
- **Withdrawable `keep`.** Planner state that must be recomputed after the world changes is `keep`, so
  it needs a hand-rolled version tag (the epoch) and a cleanup rule per template. A way to scope `keep`
  facts to a generation would remove five rules.
- **Subgoal identity is a string** built by `subgoal_id`. That is my choice, not a limit: a list key such as
  `[parent, cond]` works and joins as fast, and would not depend on how the names are spelled.
