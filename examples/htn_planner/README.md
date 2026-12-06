# HTN planner

A hierarchical task network planner, the next step after the [travel planner](../travel_planner/). A **compound task** is
decomposed by one of its **methods**: an ordered list of subtasks with a cost and preconditions. Several methods can
compete for the same task, subtasks can be compound too, and the planner finds the cheapest complete decomposition and
reads off the plan: the primitive **operators**, in execution order.

This removes the travel planner's main limit. A script there had at most one subgoal (`Needs`), because cost was
accumulated along a chain. A method here can have any number of subtasks, and their costs add up.

```bash
python -m predicate check examples/htn_planner
python -m predicate test  examples/htn_planner
python -m pytest tests/test_htn_planner.py
```

## The domain

[`domain/trip.pred`](domain/trip.pred) plans a business trip three ways, with a nested choice inside one of them:

| Task | Method | Subtasks | Needs |
|---|---|---|---|
| `business_trip` | `by_car` (cost 5) | drive, check in | a car |
| | `by_rail` | buy ticket, take the train, check in | money, a running railway |
| | `by_air` | buy ticket, **`reach_airport`**, fly, hotel transfer, check in | money |
| `reach_airport` | `bus_and_train` | bus, train | buses running |
| | `taxi` | taxi | money |
| | `walk_and_train` | walk, train | |

By hand: by car 5 + 220 + 5 = 230; by rail 60 + 180 + 5 = 245; by air 120 + 28 + 90 + 25 + 5 = 268, where reaching the
airport costs 28 by bus and train (the taxi is 35, walking 32). Each method wins in some world: take away the car and the
railway wins; take away the railway and the air route does, and with no bus the nested choice moves to walking, making it
272; with neither money nor a car nothing can be done and the planner says so.

## How it works

| Concept | `.pred` |
|---|---|
| Primitive task | `Operator(name, cost)` |
| Compound task | `Method(id, task, cost, subs)` + `Sub(method, seq, task)`, one per ordered subtask |
| Precondition | `Requires(target, cond)` on an operator or a method, checked against `Holds` |
| Usable | `Usable(target)`: all of its preconditions hold |
| Cost of a method | `Prefix(method, k, cost)`: the method's own cost plus its first `k` subtasks, built left to right |
| Cost of a task | `Cost(task, cost, via)`: its cheapest usable method (`via`), or the operator itself (`via: ""`) |
| The answer | `Node(goal, path, task, via)` is the decomposition tree; `PlanStep(goal, path, op)` are its leaves |
| Order | `path` is fixed width: a child of `p` is `p.(100+k)`, so sorting the paths gives the execution order |
| Nothing works | `Impossible(goal, task)` |

Costs are found bottom-up by relaxation: a cost, and each prefix, is improved in place until nothing is cheaper. Every
step costs something, so it stops, even when tasks refer to each other in a cycle. The tree is then read off top-down
from the settled costs. It is derived, not asserted with `keep`, so it follows the costs: add a fact that opens a cheaper
method and the plan is rebuilt (tested), with no epoch machinery.

## Validation

The rule tests (`rules/htn.test.pred`) check the hand-computed costs above, the order of the steps, the nested choice,
impossible goals, and a world change that replaces the plan. Removing any of `prefix_improve`, `method_improves`,
`method_usable` or `expand` fails tests.

[`tests/test_htn_planner.py`](../../tests/test_htn_planner.py) checks the planner against two oracles that share no code
with it, on random task networks (operators with preconditions, competing methods of up to four subtasks, shared
subtasks, tasks that refer to themselves):

- **Exhaustive search** over every decomposition (40 small networks: 97 feasible and 77 impossible tasks, 40 with
  competing completions of different cost, 55 self-referential). The planner's cost for every task must equal the true
  cheapest, and the tree it extracts must be a valid decomposition: each node's method belongs to its task, the children
  are the method's subtasks in order, the leaves are usable operators, the parts sum to the cost, and the plan steps are
  the leaves in path order.
- **A fixpoint oracle** for networks too large to enumerate, itself checked against the exhaustive one on the small ones.

| Tasks | Methods | Subtask links | Time | Matches oracle |
|---|---|---|---|---|
| 60 | 155 | 379 | 0.2 s | yes |
| 150 | 356 | 904 | 0.4 s | yes |
| 400 | 976 | 2,388 | 2.5 s | yes |
| 1,000 | 2,490 | 6,225 | 5.6 s | yes |

## Limits

This is HTN **decomposition**, not yet HTN planning over a changing world.

- **Preconditions see the starting world only.** An operator's effects do not change what later steps may assume, so
  "buy a ticket, then spend the money" and budgets are not modelled. That needs a world state carried along each branch of
  the decomposition, and is the next step.
- **Tasks are ground.** A method is written out for the tasks it applies to; there are no variables, so a schema like
  `travel(X, Y)` has to be instantiated by hand or by a generator.
- **Totally ordered.** Subtasks run in the order listed; there are no partial-order or interleaving constraints.
- A tie between equally cheap methods is broken arbitrarily.
- One tree per goal, built from the cheapest decomposition; it does not offer alternatives.

## Language review

The language was enough, but the same three gaps showed up again:

- **A `sum` over matching facts.** A method's cost is a sum over its subtasks, so it is accumulated by hand in `Prefix`,
  one fact per prefix. An aggregate conditional element would remove a template and three rules.
- **Keys are strings here by my choice, not by necessity.** A node's identity is a string path (`"1.102.101"`, padded to a
  fixed width so it sorts). A list such as `[1, 102, 101]` works as a key, joins as fast as a string, and orders element-wise in
  a pattern (checked), so the string trick was unnecessary.
- **Task parameters.** Without variables in a task name, the library cannot say "travel from X to Y" once. (Added later, as
  builtins plus a grounding layer: see [`htn_params`](../htn_params/).)
