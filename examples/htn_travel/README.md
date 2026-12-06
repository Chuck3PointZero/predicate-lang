# HTN travel planner

The [travel planner](../travel_planner/) rebuilt on the [stateful HTN planner](../htn_state/), so a trip can depend on **what you
have and what it costs**, not just on how the places connect. The travel planner finds the quickest chain of legs. This one plans in
a world with a budget:

- **Fares are paid** from a limited amount of money, so the quickest route may be unaffordable.
- **A day pass** makes bus and train rides free once bought. Whether it pays for itself depends on the route and the budget.
- **A passport** is needed to fly, and can only be got at home, before you set off.

It uses the same rules as `htn_state`, byte for byte; only the library is new, and it is generated.

```bash
python -m predicate check examples/htn_travel
python -m predicate test  examples/htn_travel
python -m pytest tests/test_htn_travel.py
python examples/htn_travel/tools/make_domain.py > examples/htn_travel/domain/trip.pred     # regenerate the library
```

## The library

[`tools/make_domain.py`](tools/make_domain.py) builds the library from a list of legs. A leg has a mode, minutes and a fare, and
may be taken with a day pass (`pass_ok`) or need a passport.

| | |
|---|---|
| Each leg | an operator that needs you at its start, moves you to its end, and pays its fare |
| A leg a pass covers | a second operator that needs `has:pass` and pays nothing |
| `get_passport` | needs `at:HOME`; 30 minutes, 10 money; adds `has:passport` |
| `buy_pass` | anywhere; 2 minutes, 12 money; adds `has:pass` |
| `reach_B` | right-recursive: *you are already at B*, or *take some leg from where you are, then `reach_B`* (one method per leg, each applicable only where its leg starts) |
| `trip_to_B` | optional preparations, then `reach_B`: plain, with passport, with pass, or with both |

Right recursion matters. `reach_B` is "leg, then `reach_B`", not "`reach_X`, then leg", so the pending task list never grows; the
route unrolls through the *world*, and the search is over (place, money, pass, passport).

## The demo network

HOME → STN (foot 12, bus 8 for 3); STN → APT_E (train 20 for 6); HOME → APT_E (taxi 35 for 40); APT_E → APT_W (flight 60 for 80,
needs the passport); APT_W → CITY (train 25 for 6, taxi 40 for 45); APT_E → CITY (coach 130 for 20); HOME → CITY (drive 300, free).
Passes cover the bus and the trains.

The cheapest trip to CITY as the budget shrinks, hand-checked:

| Money | Plan | Minutes |
|---|---|---|
| 105 or more | passport, bus, train, **flight**, train: 30 + 8 + 20 + 60 + 25 (paying 10 + 3 + 6 + 80 + 6 = 105) | 143 |
| 102 to 104 | the same, but **with the day pass** (12) so the three rides are free: 10 + 12 + 80 = 102 money, 2 minutes more | 145 |
| 29 to 101 | no passport, so no flight: bus, train, **coach** (3 + 6 + 20 = 29 money) | 158 |
| 26 to 28 | the bus is too dear: **walk** to the station, train, coach (6 + 20 = 26 money) | 162 |
| under 26 | nothing left to pay a fare with: **drive** | 300 |

The day pass is the interesting row: it is bought only in a window three units wide (a budget of 102 to 104), where single fares fall just short and the
pass tips the budget over.

## How it is checked

Three independent checks of the same plans (`tests/test_htn_travel.py`):

- **Dijkstra over the explicit world graph**, written from the list of legs and *not* from the generated library. It must agree on
  the cost **and** the money left, at 20 budgets around every boundary above, and on 14 random networks (random modes, fares,
  passes and passports, three trips each). Because it is written from the legs, it also checks that the library means what it
  should. A coverage test confirms that, on those very networks, forbidding the passport changes the best trip somewhere, as does
  forbidding the pass and changing the budget.
- **The generic HTN oracle** (Dijkstra over worlds and tasks) and **a step-by-step replay** of each reported plan.
- **The generator itself**: the committed domain file is exactly what the generator writes, and the rules are exactly
  `htn_state`'s.

## What building it found

- **Silent duplicate legs.** My random generator made two `foot` legs between the same places, which got the same operator name;
  the library kept the slower one, and the planner "disagreed" with Dijkstra by exactly that difference. The planner was right
  about the library. The generator now refuses duplicate legs with an error, and so does the random test.
- **A search that explodes with money.** Money is part of a world, so a network with varied fares has a different world for every
  amount left, and one random network took over 100 seconds. Dominance pruning (see `htn_state`) cut it to 0.2 s, in 163 points.
- **Two bugs in the shared planner**, found by searching thousands of random libraries and pinned there: a fact deleted and added by
  one operator was lost, and a pruned point was never revived when a cheaper way to it appeared.

## Performance

Random networks, one traveller, every result equal to Dijkstra's:

| Places | Legs | Methods | Search points | Time |
|---|---|---|---|---|
| 6 | 11 | 108 | 131 | 0.1 s |
| 10 | 25 | 340 | 294 | 0.2 s |
| 16 | 33 | 768 | 604 | 0.6 s |

The travel planner reaches 12,000 legs, because it solved a shortest-path problem. This one solves a harder one, a shortest
path *with a budget and resources*, by searching worlds, so it is far smaller. The two answer different questions.

## Limits

- **Preparations come first.** The passport and pass are bought before travelling, not midway; a pass bought in the middle of a
  journey, or a passport got on a later pass through home, is not modelled. (It is a few more methods, but the oracle models what
  the library says.)
- **One-way legs, ground tasks.** A leg is written out per pair of places; there are no variables.
- **The objective is minutes, then money left.** There is no way to trade a little time for a lot of money.
- **Money only helps**, which the pruning relies on, and the world must be finite.
- One traveller per goal; goals do not interact.

## Language review

The language was enough. One gap keeps recurring: a generated library is the only practical way to write the same method per
leg, since without task parameters `reach(B)` cannot be written once. [`htn_params`](../htn_params/) adds them
and writes this library as 31 lines of schemas. (The search point is keyed by strings, but that was my
choice: list slots work as keys, join at nearly the same speed, and order in patterns.)
