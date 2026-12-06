# Tutorial

Three parts, each building on the last, and a standalone tutorial on distributed agents:

1. **[The `.pred` language](1-the-language.md).** Build a small library-desk program step
   by step: templates, rules, joins and negation, truth maintenance, functions, events
   and hooks, modules, tests, and the command line. The code is in
   [`examples/tutorial/library`](../../examples/tutorial/library/).
2. **[The travelling salesman](2-tsp.md).** Search with rules: phases as modules,
   choice by negation, local search to quiescence, depth-first branch and bound from the
   `recency` strategy, and pure tested functions for the numeric work
   ([`examples/tsp`](../../examples/tsp/)).
3. **[QBF with cooperating agents](3-qbf.md).** Several `.pred` engines coordinating
   through a Linda tuple space: a game-tree search written as rules, certificates that
   climb the tree, and a checker that makes shared knowledge safe
   ([`examples/qbf`](../../examples/qbf/)).

**[Job-shop scheduling with machine agents](4-jobshop.md)** stands on its own. One agent
per machine schedules a job shop through a Linda space:
- a distributed Shifting Bottleneck;
- an optimistic lock (`inp` on a token) for cheap improvement;
- a sealed-bid auction for tabu search.

The team finds the proven optimum of the classic ft06 instance, and an independent
checker verifies every schedule ([`examples/jobshop`](../../examples/jobshop/)).

You need Python 3 and `clipspy` (`pip install clipspy pytest`). Every command shown is
run from the repository root.
