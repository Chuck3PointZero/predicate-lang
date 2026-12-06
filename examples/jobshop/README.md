# Job-shop scheduling with machine agents

Schedules a job shop with one `.pred` agent per machine. The agents coordinate only
through a Linda space (the [Linda service](../../docs/linda.md), whose tuple space is a
`.pred` program). Each machine agent owns its machine's sequence. A coordinator paces the
phases but never sequences a machine itself:

1. **Lower bounds**: every machine publishes its preemptive one-machine bound, in
   parallel.
2. **Construction**: a distributed Shifting Bottleneck. Unsequenced machines solve their
   one-machine problems in parallel; the bottleneck commits; earlier machines re-optimize.
3. **Token race**: improving critical swaps, committed by whoever takes the token with
   `inp` (an optimistic lock).
4. **Tabu auction**: every machine bids its best allowed swap, using its own tabu list,
   and the coordinator awards one move per iteration.

Each phase stops at once when the makespan reaches the lower bound. An independent
checker verifies every schedule, and an exact branch and bound gives the optimum for
comparison. On ft06 the team finds the proven optimum, 55.

**Tutorial:** [`docs/tutorial/4-jobshop.md`](../../docs/tutorial/4-jobshop.md).

```sh
python examples/jobshop/host/jobshop_run.py ft06 --config team
python examples/jobshop/host/jobshop_run.py rand-10x10-s0 --config team --optimum
python examples/jobshop/host/jobshop_bench.py          # writes results/results.{json,md}
python -m pytest tests/test_jobshop.py
```

Configurations (`--config`):

| Config | Agents | Re-optimize | Token race | Tabu auction |
|---|---|---|---|---|
| `team-plain` | one per machine | | | |
| `team-sb` | one per machine | ✓ | | |
| `team-descent` | one per machine | ✓ | ✓ | |
| `team` | one per machine | ✓ | ✓ | ✓ |
| `solo` | one owns every machine | ✓ | ✓ | ✓ |

Construction and the auction make the same decisions whichever agent owns which machine.
The race doesn't: when two machines both have an improving move, the first `inp` to arrive
wins, so `solo` and `team` can follow different paths from there.

```
examples/jobshop/
  agents/rules/   vocab.pred        talking to the space (Op / Reply / Event)
                  shop.pred         the instance and schedule every agent rebuilds from the
                                    space; heads, tails, Schrage's rule, the preemptive bound,
                                    critical swaps (with tests)
                  machine.pred      a machine agent: bound, solve, commit, re-optimize, race
                                    for the token, bid in the auction
                  coordinator.pred  publishes the instance, paces the phases, keeps the best
                                    schedule, answers
  host/           jobshop_run.py    deterministic runner: agents + space, one instance
                  jobshop_bench.py  every configuration on a fixed set of instances
                  jobshop_tools.py  independent oracles: instances, schedule checker, exact
                                    branch and bound
  results/        benchmark results
```

## Results

| Instance | LB (trivial / agents) | Optimum | team-plain | team-sb | team-descent | team | solo |
|---|---|---|---|---|---|---|---|
| ft06 | 47 / 52 | 55 | 60 | 58 | 58 | 55 | 55 |
| rand-6x6-s0 | 410 / 476 | 476 | 505 | 505 | 476 | 476 | 476 |
| rand-6x6-s1 | 525 / 526 | 594 | 701 | 676 | 636 | 594 | 594 |
| rand-6x6-s2 | 430 / 501 | 542 | 564 | 584 | 584 | 542 | 542 |
| rand-6x6-s3 | 435 / 451 | 520 | 612 | 558 | 537 | 520 | 530 |
| rand-6x6-s4 | 374 / 378 | 418 | 538 | 474 | 474 | 421 | 421 |
| rand-8x6-s0 | 555 / 560 | 560 (best found) | 563 | 560 | 560 | 560 | 560 |
| rand-8x6-s1 | 578 / 662 | 701 | 934 | 816 | 791 | 723 | 723 |
| rand-8x6-s2 | 560 / 589 | 651 | 854 | 751 | 744 | 651 | 651 |
| rand-10x5-s0 | 614 / 614 | 614 | 622 | 614 | 614 | 614 | 614 |
| rand-10x5-s1 | 770 / 770 | 770 | 770 | 770 | 770 | 770 | 770 |
| rand-10x10-s0 | 588 / 778 | 906 (best found) | 1139 | 963 | 963 | 820 | 820 |
| rand-10x10-s1 | 611 / 794 | 828 (best found) | 904 | 812 | 812 | 794 | 794 |

How to read it:
- **All 65 schedules passed the independent checker.**
- **LB** gives the textbook bound, then the agents' bound.
- **Optimum** comes from the exact branch and bound. "Best found" means it didn't finish
  within 120 s, so the number is only the best schedule it reached.
- **The agents can prove optimality themselves.** A makespan equal to the agents' bound
  is optimal, and the run stops there. That covers five instances, including two the
  branch and bound couldn't prove: `rand-8x6-s0` and `rand-10x10-s1`.
- **The full team finds the optimum on 10 of the 12 instances where it is known.** It is
  0.7% above on `rand-6x6-s4` and 3.1% above on `rand-8x6-s1`.
- **On `rand-10x10-s0`**, where the optimum is unknown, the team finds 820, within 5.4% of
  its own bound. The branch and bound's best in 120 s is 906.
- **Simulated parallel time** on `rand-10x10-s0`: 19.0 s for the ten-agent team against
  55.9 s for one agent owning every machine.

Reproduce it with `python examples/jobshop/host/jobshop_bench.py` (about an hour).
