# HTN planner with a changing world

The second HTN step, after [`htn_planner`](../htn_planner/). There, a method's preconditions were checked against the
starting world only, so nothing a plan did could matter to a later step. Here the **world evolves along each branch of
the decomposition**: every operator has preconditions on the world and changes it, a method applies only if the world *at
that point* satisfies its preconditions, and each subtask sees what the earlier ones left behind. That is the difference
between decomposing a task and planning in a world.

```bash
python -m predicate check examples/htn_state
python -m predicate test  examples/htn_state
python -m pytest tests/test_htn_state.py
```

## The world and the library

The world is a set of facts (`"at:HOME"`, `"food"`) and an amount of money.

| | |
|---|---|
| `Operator(name, cost, pre, add, del, pay, earn)` | needs every fact in `pre` and at least `pay` money; removes `del`, adds `add`, spends `pay`, receives `earn` |
| `Method(id, task, cost, pre, subs)` | decomposes `task` into the ordered `subs`, if `pre` holds when it is applied |
| `Goal(id, tasks, state, money)` | do `tasks`, in order, starting from this world |

[`domain/errands.pred`](domain/errands.pred) is an errands day: start at home with a little money, get cash at the bank, buy
food at the shop (30), post a letter (5), and be home to cook and eat. You can walk between places or take a taxi (3 minutes
instead of 6 to 12, but 15 money), and the bank is the only source of money. The world matters in three ways:

- **Where you are.** `go_BANK` has one method per place you might be coming from, each applicable only if you are there, plus
  one for already being there. The same task does a different thing in a different world, with no variables needed.
- **What you have.** The shop wants 30 before the bank has paid out; a taxi spends cash the shopping needs.
- **What you did.** Dinner needs the food, so the shop comes first; a place you are already at costs nothing to go to.

Hand-checked, from home:

| Money | Cheapest plan | Cost |
|---|---|---|
| 100 | skip the bank, taxi everywhere: 3 + 10 + 3 + 4 + 3 + 25 | 48 |
| 20 | taxi to the bank (leaving 5), withdraw, walk to the shop and the post office, taxi home: 3 + 5 + 6 + 10 + 7 + 4 + 3 + 25 | 63 |
| 5 | too little for a taxi, so walk to the bank first: 10 + 5 + 6 + 10 + 7 + 4 + 3 + 25 | 70 |

More money buys speed, and the plan changes shape to spend it.

## How it works

A **search point** is the world and the tasks still to do, reached at some cost. Its first task is either

- an **operator**: applicable if its preconditions hold and the money covers `pay`; the next point has the changed world and
  one task fewer; or
- a **compound task**: for each method whose preconditions hold in this world, the next point has the method's subtasks in
  place of the task, in the same world.

Starting from the goal, every reachable point is visited and its cost improved in place until none is cheaper. That terminates
when the set of worlds is finite and no step has a negative cost. The cheapest point with no tasks left is the end of the plan;
each point remembers the predecessor and step on its cheapest known way, and `step_back` follows them to give the `Trace` of
methods and operators, in order.

Among finished points of equal cost, the one with the **most money left** is chosen (a point's money is part of the point, so two
ways to the same point always spend the same, and a tie in cost can only differ at the end); then the smaller world key, so
the answer is deterministic.

Two things keep the search small and fast (see Performance): expansions only *propose* `Cand` facts, which separate rules settle
against the points already known; and **dominance pruning** marks a point `dead` when another has the same facts and remaining
tasks, at least as much money and no greater cost. Whatever can be done from the dead point can be done from the other, so it is
not expanded. It is exact because money only ever helps (it is compared only with what an operator pays), and a dead point is
**revived** if a cheaper way to it turns up, since it is then no longer dominated.

## Validation

The rule tests (`rules/htn.test.pred`) check the hand-computed costs above, applicability (preconditions, the budget), that
tasks see earlier effects, that a precondition prunes whole methods, the order of the trace, the most-money tie-break, and
that a fact an operator both deletes and adds is still there afterwards.

[`tests/test_htn_state.py`](../../tests/test_htn_state.py) checks the planner against code that shares nothing with it
([`tests/htn_oracle.py`](../../tests/htn_oracle.py)):

- **An oracle**: Dijkstra over (world, remaining tasks) with a heap, in plain Python. The planner's cost *and* the money left
  must equal it for the shipped errands library at 11 budgets (0 to 100), for pieces of the day from each of the four starting
  places, and for 30 random domains with random preconditions, effects, costs, payments and methods (the generator is checked to
  produce solvable, unsolvable and budget-sensitive goals).
- **A replay**: the reported plan is re-executed step by step from the start world by a small interpreter that checks each
  method belongs to the task at the head, each precondition and the budget hold, and the cost and final world equal what the
  planner reported.

## What searching for failures found

Fixed seeds can miss rare cases, so I also searched thousands of random libraries for disagreements, and pinned what I found:

- **Delete-then-add.** An operator that deletes and adds the same fact lost it: `apply` added only facts "not already in the
  state", and the fact was in the state before the delete. Seeds 1016, 1031 and 1156 exposed it. Adds now apply after deletes.
- **Revival.** With dominance pruning but no revival, seeds 2574 and 3330 return a dearer plan (for example 47 where 41 is
  possible), because a point first reached expensively was marked dead and never reconsidered when a cheaper way arrived. My 30
  fixed seeds did not reach this; it was found only by searching, and the two seeds are now tests that fail without the rule.

Dropping the budget check, operator deletes, method preconditions, the cheaper-way rule, or dominance's cost or money test fails
8 to 28 tests each.

## Performance

My first version looked each candidate point up with a key computed in the rule. The engine hashes joins on pattern slots, not
on computed values, so every lookup scanned all known points, and the time per point grew with the search. Having expansions
assert a `Cand` with its key as plain slots, and settling it by joining on those slots, made it linear:

| Search | Points | First version | With `Cand` | With pruning too |
|---|---|---|---|---|
| 1 day, money 100 | 282 | 2.5 s | 0.1 s | 0.2 s |
| 2 days, money 100 | 1,430 | 130.6 s | 2.4 s | |
| 3 days, money 60 | 1,961 | 303.0 s | 5.1 s | 5.6 s |
| 4 days, money 100 | 4,652 | | 60.8 s | 59.1 s |
| 6 days, money 100 | 8,751 | | | 323.5 s |

(A "day" is the errands task; several days are several in a row.) Every one matches the oracle. Pruning does little here, because
the errands have few distinct money levels. Where money levels multiply it is decisive: on a random travel network
([`htn_travel`](../htn_travel/)) one search took over 100 s without it and 0.2 s with it, in 163 points. Past several thousand
points the search is slow, about 12 ms per point.

## Limits

- **The search is exhaustive over worlds.** It visits every reachable (world, tasks) point, so the number of points, not the
  size of the library, bounds the problem. Methods keep it small here by allowing only sensible orders; a domain whose worlds
  multiply faster than its methods prune would need a bound or a heuristic. It must also be finite: an operator that can
  create ever-new worlds without cost would not terminate.
- **Money must only help.** Dominance pruning is exact because an operator compares money only with its `pay`; a domain where
  having more money could close a door would break it.
- **One numeric resource**, `money`, and a set of facts. No other quantities, and no time or deadlines beyond the cost.
- **Tasks are ground**: no variables, so a schema like `go(X)` is written out per place (the domain file is generated).
- **Totally ordered**, one plan, ties broken by world key.

## Language review

- **Keys.** A search point's identity is written as strings (`skey`, `tkey`). That was unnecessary: list slots work as keys,
  join at nearly the same speed (4,000 lookups took 0.48 s on lists and 0.36 s on strings) and order element-wise in a pattern,
  so the world and the task list could be the key themselves. The README of an earlier example called this a language gap;
  it is not.
- **Joins on computed values scan.** This was the real cost. A `let`-bound value used in a later pattern is evaluated per
  candidate, not hashed. The workaround (assert it as a slot, join on the slot) is mechanical; the checker could warn about
  the pattern, or the compiler could do the rewrite.
- **The candidate stage is a workaround for the join above**, not for a missing aggregate: a fold over matching facts would not
  remove it.
