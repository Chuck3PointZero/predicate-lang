# Part 2: Solving the travelling salesman problem

Part 1 used rules to keep a picture of the world current. This part uses them to
**search**. The program in [`examples/tsp`](../../examples/tsp/) finds a shortest tour
through a set of cities and proves it optimal, in five phases:

| phase (module) | what it does |
|---|---|
| `setup` | distances and candidate moves, from the coordinates |
| `greedy` | a first tour by nearest neighbour |
| `improve` | 2-opt local search, until no move helps |
| `exact` | depth-first branch and bound, seeded with the 2-opt tour |
| `report` | the search space is empty, so the best tour is optimal |

Along the way you will see the techniques that matter for search programs:
- phases as modules on the focus stack;
- choice by negation;
- local search as "one rule, run to quiescence";
- depth-first search for free from the `recency` strategy;
- moving numeric work into pure, tested functions;
- one idiom that silently cost this program 100×.

## 1. Run it first

```
$ python -m predicate run examples/tsp --facts examples/tsp/data/ten.facts
  Optimal(tour: ["Amsterdam", "Frankfurt", "Geneva", "Innsbruck", "Jena", "Berlin",
                 "Hamburg", "Copenhagen", "Edinburgh", "Dublin"], cost: 243, proved: true, nodes: 241)
quiescent · 505 firings
```

The input is one fact (`data/ten.facts`):

```pred
Problem(names: ["Amsterdam", "Berlin", "Copenhagen", …, "Jena"],
        xy: [[49, 52], [80, 50], [72, 69], [5, 54], [22, 74], [57, 38], [50, 15], [66, 56], [70, 20], [72, 42]])
```

The best tour so far, phase by phase:

| after | tour cost |
|---|---|
| nearest neighbour | 263 |
| 2-opt (2 improving moves) | 256, then 246 |
| branch and bound (241 partial tours expanded) | **243**, proved optimal |

## 2. Phases are modules

```toml
[engine]
# Phases run in this order: each module fires until its agenda is empty, then pops.
focus = ["setup", "greedy", "improve", "exact", "report"]
```

Each phase is a module with a single job. The focus stack runs them in order: `greedy` only
starts once `setup` has nothing left to do. No rule says "now start phase 2". The phases
also share a vocabulary module, `vocab`, holding the templates and pure functions:

```pred
template Problem: state, input { names: list[str]; xy: list[list[int]] }
template Metric: state { m: list[list[int]]; n: int }
template Dist: state   { a: int; b: int; d: int }
template Pair: state   { i: int; j: int }

## The best complete tour found so far.
template Incumbent: state { order: list[int]; cost: int; source: str }

## Branch and bound: a partial tour with an admissible lower bound on its completions.
## `depth` = len(path), kept as a typed slot so tests on it run natively in CLIPS.
template Partial: state { path: list[int]; depth: int; cost: int; bound: int }

template Optimal: state, output { tour: list[str]; cost: int; proved: bool; nodes: int }
```

## 3. `setup`: Python where Python is right, facts where joins are

```pred
module setup (strategy: breadth)
use vocab.*

extern python "ext.geometry" {
  fn matrix(xy: list[list[int]]) -> list[list[int]]
}

rule metric
  salience sense
when
  Problem(xy: xy)
then
  assert Metric(m: matrix(xy), n: len(xy)) keep
end

rule distances
when
  Metric(m: m, n: n)
then
  for i in range(n) {
    for j in range(n) {
      if i != j {
        assert Dist(a: i, b: j, d: m[i][j]) keep
      }
    }
  }
end
```

`extern python` declares a function implemented in `ext/geometry.py`, marked `@pure_fn`
there. The distance matrix is plain arithmetic, so it belongs in a function. Distances
are *also* turned into `Dist` facts, because the next phase chooses cities by **joining**
on them, and joins only work on facts.

## 4. `greedy`: choice by negation, progress by `modify`

```pred
rule begin
when
  Metric(n: n)
  not Build()
  not Incumbent()
then
  assert Build(last: 0, order: [0], cost: 0) keep
end

## Go to the nearest unvisited city (ties: the lower-numbered city).
rule nearest
when
  b = Build(last: l, order: order, cost: cost)
  Dist(a: l, b: c, d: d)
  check c not in order
  not {
    Dist(a: l, b: c2, d: d2)
    check c2 not in order
    check d2 < d or (d2 == d and c2 < c)
  }
then
  modify b(last: c, order: order + [c], cost: cost + d)
end
```

`nearest` says what the next city *is*, not how to find it: an unvisited city with no
closer unvisited city. That is Part 1's minimum-by-negation, with a block of conditions
inside `not { … }`. The `modify` makes the tour one city longer. The new `Build` fact is
a new match for `nearest`, so the rule fires again, once per city. A third rule,
`close_tour`, turns the finished `Build` into the first `Incumbent`.

## 5. `improve`: local search is one rule

```pred
rule two_opt_step
when
  inc = Incumbent(order: o, cost: c)
  Metric(m: m)
  Pair(i: i, j: j)
  check gain(m, o, i, j) > 0
then
  modify inc(order: two_opt(o, i, j), cost: c - gain(m, o, i, j), source: "2-opt")
end
```

2-opt reverses a stretch of the tour when that shortens it. The whole local search is
this one rule: while some `Pair` improves the tour, apply it. When no pair improves it,
the rule has no matches, the module is quiescent, and the tour is a 2-opt local optimum.
"Run until nothing matches" *is* the stopping criterion.

The arithmetic is in pure functions in `vocab`, each with its own `test pred`:

```pred
## 2-opt: reversing order[i+1..j] replaces edges (i, i+1) and (j, j+1) by (i, j) and (i+1, j+1).
fn gain(m: list[list[int]], o: list[int], i: int, j: int) -> int = (
  m[o[i]][o[i + 1]] + m[o[j]][o[(j + 1) % len(o)]]
  - m[o[i]][o[j]] - m[o[i + 1]][o[(j + 1) % len(o)]])

fn two_opt(o: list[int], i: int, j: int) -> list[int] =
  slice(o, 0, i + 1) + reverse(slice(o, i + 1, j + 1)) + slice(o, j + 1, len(o))

test pred two_opt {
  two_opt([0, 1, 2, 3, 4], 0, 3) == [0, 3, 2, 1, 4]
  two_opt([0, 1, 2, 3, 4], 1, 4) == [0, 1, 4, 3, 2]
}
```

## 6. `exact`: branch and bound

A `Partial` is a tour still being built, with a **lower bound** on the cost of any way to
finish it. Three rules do the search:

```pred
rule expand
  salience procedure
when
  Metric(m: m, n: n)
  Incumbent(cost: best)
  p = Partial(path: path, depth: d, cost: cost)
  check d < n
then
  retract p
  assert Counted(kind: "expanded", path: path) keep
  for kid in worst_first(children(m, path, cost, n, best)) {
    assert Partial(path: path + [kid[0]], depth: d + 1, cost: kid[1], bound: kid[2]) keep
  }
end

rule prune
  salience guard
when
  Incumbent(cost: best)
  p = Partial(path: path, bound: b)
  check b >= best
then
  retract p
  assert Counted(kind: "pruned", path: path) keep
end

rule finish
  salience guard
when
  Metric(m: m, n: n)
  inc = Incumbent(cost: best)
  p = Partial(path: path, depth: n, cost: cost)
then
  retract p
  if cost + m[last(path)][0] < best {
    modify inc(order: path, cost: cost + m[last(path)][0], source: "branch and bound")
  }
end
```

What makes this work:

- **Depth-first search for free.** The module uses `strategy: recency`: the newest match
  fires first. `expand`'s children are the newest `Partial` facts, so one of them is
  expanded next: depth-first, with no stack or selection logic. `worst_first` asserts the
  children worst-first, so the most promising child is the newest and goes first.
- **Pruning wins.** `prune` and `finish` are in band `guard`, above `expand`'s
  `procedure`. When the incumbent improves, every open partial that can no longer beat it
  is removed before another expansion happens.
- **The bound is a tested function.** `children` keeps only children whose bound beats
  the incumbent. The bound is the path so far, plus a minimum spanning tree over the
  unvisited cities, plus the cheapest edges into and out of that set. The spanning tree is
  computed in `.pred` with `fold`, carrying a tuple as state:

```pred
fn prim_step(m: list[list[int]], nodes: list[int],
             state: tuple[list[bool], list[int], int]) -> tuple[list[bool], list[int], int] =
  let (in_tree, key, total) = state,
      k = len(nodes),
      u = min([(key[i], i) for i in range(k) if not in_tree[i]]).1
  in ([in_tree[i] or i == u for i in range(k)],
      [min(key[i], m[nodes[u]][nodes[i]]) for i in range(k)],
      total + key[u])
```

The test file checks this spanning tree against an independent Python implementation, an
`extern` oracle used only in tests. It also checks whole runs against brute-force
enumeration:

```pred
test "nine scattered cities match brute force" {
  given {
    Problem(names: ["c0", …, "c8"], xy: [[3, 40], [17, 2], …, [45, 27]])
  }
  run
  expect quiescent
  expect Optimal(proved: true, cost: == brute_force_optimum([[3, 40], [17, 2], …]))
  expect no Partial()
}
```

## 7. The idiom that cost 100×

The program counts expanded and pruned partials in a `Stats` fact. The obvious way is to
have `expand` match `Stats` and `modify` it. Don't. If a search rule matches a fact that
is modified on every firing, every modify rebuilds *all* of that rule's matches with the
new `Stats` as their newest fact. Under `recency` they all tie, the depth-first order is
lost, and the open list balloons.

So the search rules assert a small `Counted` marker instead, and two bookkeeping rules
fold the markers into `Stats`:

```pred
rule count_expanded
  salience sense
when
  c = Counted(kind: "expanded")
  s = Stats(expanded: e)
then
  retract c
  modify s(expanded: e + 1)
end
```

The checker now warns about the bad version (lint `L0503`). The spec's §12.7 collects
this and other idioms for rules that scale. Another one is visible in `Partial`:
`depth` duplicates `len(path)` as a typed slot, so the test `depth: n` in `finish` runs
natively in the matcher instead of calling a function.

## 8. `report`: quiescence is the proof

```pred
rule optimal
when
  ExactStarted()
  not Partial()
  Problem(names: names)
  Incumbent(order: order, cost: cost)
  Stats(expanded: k)
  not Optimal()
then
  assert Optimal(tour: names_of(names, order), cost: cost, proved: true, nodes: k) keep
end
```

`report` runs only after `exact` is quiescent. If no `Partial` is left, every branch was
expanded, completed or pruned against a valid lower bound, so the incumbent is optimal.
The rule simply states that.

## What to take away

- **Phases are modules,** sequenced by focus.
- **Choices are negations:** "no better candidate exists".
- **A loop is a rule** that `modify`s the fact it matches, and it ends when it no longer
  matches.
- **The strategy is part of the algorithm:** `recency` gives depth-first search.
- **Numeric work goes in pure functions,** tested in place and checked against an
  independent oracle.
- **Never let a search rule match a fact that changes on every firing.**

## Exercises

1. **Best-first search.** Change `expand` to take the partial with the lowest bound:
   `not Partial(bound: < b)`. Compare nodes and time on `ten.facts`. The comment at the top
   of `exact.pred` predicts what you will see; why does the cost of that negation grow?
2. **A weaker bound.** Replace `path_bound` with "cheapest edge out of the last city". Run
   the tests: which still pass, and how many nodes does the ten-city instance take now?
3. **Or-opt.** Add a second local-search rule to `improve` that moves one city to a
   different position. Write its `gain` as a `fn` with a `test pred` first. Does the
   order of `two_opt_step` and your rule matter?
