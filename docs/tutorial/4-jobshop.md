# Job-shop scheduling with machine agents

This tutorial stands on its own. It builds a team of `.pred` agents that schedules a job
shop, one agent per machine, coordinating only through a Linda tuple space. The team
finds the proven optimum of Fisher and Thompson's classic 6×6 instance (makespan 55), and
an independent checker verifies every schedule it reports. The code is in
[`examples/jobshop`](../../examples/jobshop/).

It helps to have read [part 1](1-the-language.md) for the language. [Part 3](3-qbf.md)
used the same Linda plumbing for a different kind of team, but you don't need it here.

You will see:
- how to split a combinatorial problem so that each agent owns a piece of the answer;
- the Shifting Bottleneck heuristic, run as a conversation through the space;
- **two ways to choose between agents' proposals**: an optimistic lock (`inp` on a token)
  and a sealed-bid auction. When each one is the right tool, and what a race costs in
  reproducibility;
- rules that wait for *data* (a schedule version) rather than for a message order;
- how to check a team's answer with code that shares nothing with it.

## 1. The problem

A job shop has *n* jobs and *m* machines. Each job is a fixed sequence of *m*
operations, one on each machine, each with a duration. A machine runs one operation at a
time and never interrupts it. Choose an order for each machine's operations so that the
last job finishes as early as possible. That finishing time is the **makespan**.

Operation `o = j * m + k` is the *k*-th operation of job *j*. Here is `ft06`, written as
`machine duration` pairs per job:

```
2 1  0 3  1 6  3 7  5 3  4 6
1 8  2 5  4 10 5 10 0 10 3 4
2 5  3 4  5 8  0 9  1 1  4 7
1 5  0 5  2 5  3 3  4 8  5 9
2 9  1 3  4 5  5 4  0 3  3 1
1 3  3 3  5 9  0 10 4 4  2 1
```

A schedule is one sequence per machine. Start times follow: every operation starts as
soon as its job predecessor and its machine predecessor have finished. Picture the
**disjunctive graph**: an arc from each operation to the next one in its job, and an arc
from each operation to the next one on its machine's sequence. For every operation:
- its **head** `r(o)` is the longest path into it, its earliest start;
- its **tail** `q(o)` is the longest path out of its end, the work that must still follow it.

The makespan is `max r(o) + d(o) + q(o)`. An operation is **critical** when that sum
equals the makespan.

Job shop is NP-hard and notoriously so: a 10×10 instance from 1963 stayed open for 26
years. It sits between the two earlier examples. The travelling salesman has one tour to
improve, and QBF is a two-player game. A job shop has *m* interacting pieces, the machine
sequences, and each one has a natural owner.

## 2. The team

One agent per machine owns that machine's sequence. Only the machine's owner ever writes
it. A coordinator publishes the instance and paces the phases, but it never sequences
anything itself: it only compares what the machines report.

| Tuple | Written by | Meaning |
|---|---|---|
| `("jobshop", n, m)`, `("job", j, "m0 d0 …")` | coordinator | the instance |
| `("lb", mc, bound)` | machine | a lower bound from machine `mc` alone |
| `("solve", r, k)` | coordinator | round `r`: every unsequenced machine, solve yourself given the `k` committed sequences |
| `("sub", r, mc, c, seq)` | machine | my one-machine makespan `c` and the sequence that achieves it |
| `("pick", r, mc, ver)` | coordinator | `mc` is the bottleneck: commit your sequence as version `ver` |
| `("seq", mc, ver, "o o …")` | machine | the committed sequence of `mc` (the highest version wins) |
| `("reopt", ver, mc)` | coordinator | re-solve `mc` with every other sequence fixed |
| `("token", v)`, `("best", v, c)`, `("idle", v, mc)` | race | improvement by optimistic lock (§6) |
| `("iter", it, v, best)`, `("offer", …)`, `("move", it, mc, ver)` | auction | improvement by tabu search (§7) |
| `("stop")` | coordinator | done |

Every agent subscribes to the tuples it needs with `event` (rd semantics, existing
tuples included) and rebuilds the shared state locally. Nothing else connects the agents.

Run it:

```sh
python examples/jobshop/host/jobshop_run.py ft06 --config team
python examples/jobshop/host/jobshop_run.py rand-10x10-s0 --config team --optimum
python -m pytest tests/test_jobshop.py
```

The runner is deterministic. Each round, each agent in turn:
1. receives its inbox;
2. runs its engine for a bounded number of rule firings;
3. submits the operations it produced to an in-process Linda space with a logical clock.

The same instance and configuration therefore always give the same run. The report gives
the makespan and the agents' lower bound, and says whether the independent checker
accepted the schedule.

## 3. The shared view: `shop.pred`

Every agent runs the same `shop` module, which rebuilds the instance and the current
schedule from the tuples it hears about:

```
template Schedule: state { seqs: list[list[int]]; vers: list[int]; version: int }

rule apply_seq
  salience sense
when
  e = Event(fields: f)
  check head(f) == "seq"
  s = Schedule(seqs: ss, vers: vs, version: v)
  let mc = int_at(f, 1)
  let ver = int_at(f, 2)
then
  retract e
  if ver > vs[mc] {
    modify s(seqs: [if k == mc then ints(f[3].1) else ss[k] for k in range(len(ss))],
             vers: [if k == mc then ver else vs[k] for k in range(len(vs))],
             version: max(v, ver))
  }
end
```

Versions do two jobs here:
- **Late or repeated messages are harmless.** An older version never overwrites a newer
  one.
- **Any rule can wait for a particular state of the world.** It writes
  `Schedule(version: v)` in its conditions and simply doesn't match until that version has
  arrived. You will see this pattern in almost every phase below. It is why no agent
  needs to know the order in which the space delivers messages.

The rest of `shop.pred` is pure, tested functions:
- **Heads and tails** are longest paths, computed by relaxation passes. A pass recomputes
  every head from its job predecessor and its machine predecessor. The language has no
  recursion and no `while`, so the passes are a `fold` over at most *N* steps, and a flag
  in the accumulator makes the steps after convergence free:

  ```
  fn heads(m: int, dur: list[int], mp: list[int]) -> list[int] =
    fold(range(len(dur)), ([0 for o in dur], false), ((r, done), i) =>
      if done then (r, true) else (let r2 = head_pass(m, dur, mp, r) in (r2, r2 == r))).0
  ```

  If the machine sequences contradict the job orders, the graph has a cycle and the heads
  never settle. `acyclic` checks that one more pass changes nothing.
- **Schrage's rule** schedules one machine whose operations have release times (heads)
  and tails. Whenever the machine is free, it runs the released operation with the longest
  tail.
- **The preemptive one-machine bound** is computed for every pair of operations *a* and
  *b*: take the set `{o : r(o) ≥ r(a), q(o) ≥ q(b)}`. Its operations cannot start before
  `r(a)`, they need their total duration, and the last one leaves a tail of at least
  `q(b)`. A bug worth recording: the first version counted *empty* sets too, and so
  "proved" bounds above the optimum. The test that catches it is in the file:

  ```
  test pred machine_bound {
    machine_bound([0, 1], [0, 0], [0, 0], [3, 4]) == 7
    machine_bound([0, 1], [0, 5], [10, 0], [3, 4]) == 13   # {0}: 0 + 3 + 10
    machine_bound([0, 1], [0, 0], [0, 6], [3, 4]) == 10    # {1}: 0 + 4 + 6; {0, 1}: 0 + 7 + 0
  }
  ```

## 4. Lower bounds in parallel

Once the instance is loaded, every machine agent publishes the bound of its own machine,
with heads and tails taken from the job orders alone:

```
rule bound
when
  Role(name: "machine")
  Loaded()
  Shop(m: m, mach: mc, dur: d)
  Owns(machine: k)
  not BoundSent(machine: k)
then
  assert BoundSent(machine: k) keep
  assert Op(tag: "lb", op: "out",
            fields: [s_f("lb"), i_f(k), i_f(machine_bound(ops_of(mc, k), heads(m, d, [-1 for o in d]),
                                                         tails(m, d, [-1 for o in d]), d))]) keep
end
```

The coordinator's lower bound is the largest of the *m* bounds. It is much stronger than
the textbook `max(longest job, busiest machine)`: 778 against 588 on `rand-10x10-s0`. It
also gives the search a stopping rule: a schedule whose makespan equals the bound is
optimal, and every phase ends at once when one is found.

## 5. Construction: the Shifting Bottleneck as a conversation

The Shifting Bottleneck heuristic (Adams, Balas and Zawack, 1988) sequences one machine
at a time, choosing the machine that currently constrains the schedule most. Spread over
agents, it becomes rounds of a conversation:

1. The coordinator writes `("solve", r, k)`.
2. Every unsequenced machine solves its one-machine problem, with heads and tails from the
   sequences committed so far, and answers `("sub", r, mc, c, seq)`.
3. The coordinator picks the largest `c`, the bottleneck, and writes `("pick", r, mc, ver)`.
4. That machine commits `("seq", mc, ver, …)`.
5. Each machine sequenced earlier is asked, one at a time, to re-optimize its sequence
   with all the others fixed.

The solving rule waits for data, not for a message:

```
rule solve
when
  Solve(round: r, k: k)
  Owns(machine: mc)
  Schedule(seqs: ss, vers: vs)
  check vs[mc] < 0 and count(1 for v in vs if v >= 0) == k
  not Sub(round: r, machine: mc)
  Shop(m: m, mach: mach, dur: d)
  let sol = schrage(ops_of(mach, mc), heads(m, d, mpred(mach, ss)), tails(m, d, msucc(mach, ss)), d)
then
  assert Sub(round: r, machine: mc, seq: sol.1) keep
  assert Op(tag: "sub", op: "out", fields: [s_f("sub"), i_f(r), i_f(mc), i_f(sol.0), s_f(show(sol.1))]) keep
  assert Trace(event: "solve") keep
end
```

`count(...) == k` means "I have seen all *k* committed sequences". If the `solve` tuple
overtakes a `seq` tuple, the rule just waits. The coordinator works the same way: each
phase checks `Schedule(version: v)` for the version it is waiting for.

The coordinator's whole state is one `Ctl` fact with a `phase` slot. Each phase is a rule
that matches `Ctl(phase: …)` and modifies it to move on. Here is the pick:

```
rule pick
when
  c = Ctl(phase: "subs", round: r, ver: v, k: k, offers: os, order: od)
  Shop(m: m)
  check len(os) == m - k
then
  modify c(phase: "commit", ver: v + 1, order: od + [bottleneck(os)], queue: od)
  assert Op(tag: "out", op: "out", fields: [s_f("pick"), i_f(r), i_f(bottleneck(os)), i_f(v + 1)]) keep
  assert Trace(event: "bottleneck", detail: str(bottleneck(os))) keep
end
```

**Check against a plain Python version.** Before trusting the agents, I wrote the same
heuristic as a short script in ordinary Python. The agents' first run gave
66 on ft06 and the prototype gave 58. The difference was one detail: the agents
re-optimized earlier machines in machine-number order, the prototype in the order they
were committed. Run in machine-number order, the prototype also gives 66. With commit
order, both give 58. A distributed program that agrees with a short sequential one on
every instance is much easier to trust. `tests/test_jobshop.py` keeps those numbers
(60 without re-optimization, 58 with it).

## 6. Improvement 1: the token race

Shifting Bottleneck builds a good schedule, not an optimal one. The classical improvement
is the **critical swap**: exchange two adjacent operations on a machine when both are
critical and the second starts the instant the first ends. Van Laarhoven, Aarts and
Lenstra showed these are the only adjacent swaps that can shorten the schedule, and that
they never create a cycle.

Each machine can find its own best swap. But two machines must not both commit a move
computed against the same schedule, because the second move's evaluation would be stale.
The Linda answer is a **token** used as an optimistic lock:

```
rule propose
when
  Best(v: v, c: c)
  Schedule(seqs: ss, version: v)
  Owns(machine: mc)
  not Tried(v: v, machine: mc)
  not Stopped()
  Shop(m: m, mach: mach, dur: d)
  let move = best_swap(m, mach, d, ss, mc)
then
  assert Tried(v: v, machine: mc) keep
  if move.0 >= 0 {
    assert Want(v: v, machine: mc, seq: move.1, c: move.0) keep
    assert Op(tag: "tok:" + str(mc), op: "inp", fields: [s_f("token"), i_f(v)]) keep
  } else {
    assert Op(tag: "idle", op: "out", fields: [s_f("idle"), i_f(v), i_f(mc)]) keep
  }
end
```

Every machine with an improving move tries `inp ("token", v)`. Exactly one succeeds: `inp`
removes the tuple atomically, so the others get `none`. The winner writes its sequence as
version `v + 1`, then `("best", v + 1, c)`, then `("token", v + 1)`, and everyone
recomputes against the new schedule. The losers lose nothing but the computation. The
race ends when all *m* machines report `idle` for the same version: a local optimum.

The race is cheap: there is no barrier, and moves proceed as fast as machines find them.
It is also correct by construction, because a move is committed only against the exact
version it was computed on.

Its limit is that it only accepts *improving* moves. On ft06 the constructed schedule (58)
is already a local optimum for critical swaps. On `rand-10x10-s0` the schedule after
construction (963) is too. The race has nothing to do on either.

**A bug the race found.** The first version never won a race: the `inp` succeeded, but
`won_token` never fired. The module focus order listed `vocab` first, and `vocab`
contains a cleanup rule that retracts `ok` replies nobody wanted. Because `vocab` was
first on the focus stack, its rules ran before `machine` got to see the reply. Salience
orders rules *within* a module, not across modules on the focus stack. The fix is one
line in `predicate.toml`:

```toml
[engine]
# vocab last: its cleanup rules drop the replies no other module wanted
focus = ["shop", "machine", "coordinator", "vocab"]
```

## 7. Improvement 2: the tabu auction

To escape a local optimum, a search must sometimes accept a move that makes the schedule
*worse*: tabu search takes the best allowed move even when it is a step back. It then
forbids undoing that move for a while, so it doesn't fall straight back into the same
optimum. Choosing "the best move" now needs every machine's candidate at once. A race
can't do that, because the first one to grab the token wins, not the best. So the second
phase is a **sealed-bid auction**, one move per iteration:

1. The coordinator writes `("iter", it, v, best)`.
2. Every machine bids its best critical swap: `("offer", it, mc, kind, makespan, until)`.
3. The coordinator awards one move, `("move", it, mc, v + 1)`, and the winner commits it.

Who keeps the tabu list? A swap only ever involves two operations on the same machine, so
each machine keeps **its own** list in a `Memory` fact. No other agent needs to see it:

```
## The bid: kind 0 is the best move allowed (not tabu, or better than the best so far);
## kind 1, when every move is tabu, the one whose ban ends first; kind 2: no move at all.
fn bid(cands: …, tabu: list[tuple[int, int, int]], it: int, best: int) -> … =
  let ok = [t for t in cands if tabu_until(tabu, t.2, t.3) < it or t.0 < best]
  in if len(ok) > 0 then (let t = lowest(ok, [x.0 for x in ok]) in (0, t.0, 0, t.2, t.3, t.4))
     else if len(cands) > 0 then (let t = lowest(cands, [tabu_until(tabu, x.2, x.3) for x in cands])
                                  in (1, t.0, tabu_until(tabu, t.2, t.3), t.2, t.3, t.4))
     else (2, 0, 0, 0, 0, [])
```

The "better than the best so far" clause is the *aspiration criterion*: a tabu move is
allowed if it would set a new record. That is why the coordinator puts `best` in every
`iter` tuple.

The coordinator's award is a pure function with its own test:

```
test pred award {
  award([(0, 0, 60, 0), (1, 0, 58, 0), (2, 1, 50, 9)]) == 1   # allowed moves win
  award([(0, 1, 60, 12), (1, 1, 58, 14), (2, 2, 0, 0)]) == 0  # all tabu: the ban ending first
  award([(0, 2, 0, 0), (1, 2, 0, 0)]) == -1
}
```

Because the current schedule can now get worse, the coordinator keeps a copy of the best
one it has seen (`kept`) and answers with that. It stops after `patience` iterations
without improvement, after `max_iter` iterations, or at the lower bound.

The **race versus the auction** is the main design lesson of this example:

| | token race | sealed-bid auction |
|---|---|---|
| Who decides | whoever gets there first | the coordinator, after every bid is in |
| Barrier per move | none | one round trip per iteration |
| Accepts worsening moves | no: there is no global comparison | yes |
| Same result whoever owns which machine | no: the first to arrive wins | yes |
| Good for | cheap, monotone improvement | escaping local optima |

On ft06 the auction takes the schedule from 58 to 55, the proven optimum, in 322
iterations.

## 8. Ownership and the race

The configuration `solo` runs one machine agent that owns all six machines. `team` runs
six agents that own one machine each. The rules are identical: `Owns` facts decide which
machines an agent works on.

Construction and the auction are **independent of ownership**. Every choice in them is
made by the coordinator, after all the reports are in, with fixed tie-breaking. The race
is not: when two machines both find an improving move, the winner is whoever's `inp`
reaches the space first.
- In `team`, that is the agent that runs first in the round.
- In `solo`, it is whichever rule fires first inside the one engine.

On five of the six 6×6-sized instances only one machine ever had a move, and `solo` and
`team` produced identical runs. On `rand-6x6-s3`, two machines raced and different ones
won. The paths split there:

| | after the race | after the auction |
|---|---|---|
| `team` | 537 | 520 (the optimum) |
| `solo` | 549 | 530 |

Neither result is wrong, and both schedules pass the checker. This is the price of a
race: the decision depends on arrival order, so the outcome depends on timing. If you need
reproducibility across deployments, use the auction.

What ownership also changes is time. The runner measures *simulated parallel time*: each
round costs as much as its slowest agent, as if the agents ran on separate machines. On
ft06 the team takes 8.9 s against the solo agent's 17.5 s. That is about half, not a
sixth, because the coordinator and the one-at-a-time phases (picking, re-optimizing,
awarding) don't parallelize. The wall-clock time of the simulation goes the other way,
because seven engines on one CPU cost more than two.

## 9. Checking the answer

[`jobshop_tools.py`](../../examples/jobshop/host/jobshop_tools.py) shares no code with
the agents:
- `evaluate` computes start times by a topological sort, and rejects sequences that are
  not permutations or that form a cycle;
- `check` verifies job order, verifies that no machine runs two operations at once, and
  confirms the claimed makespan;
- `optimum` is an exact branch and bound over active schedules (Giffler and Thompson's
  branching). It is itself checked against brute force on small instances, and proves 55
  for ft06 in a tenth of a second.

Every run in the benchmark is checked. Each row gives the makespan from each
configuration:
- **team-plain**: bottleneck commits only, no re-optimization;
- **team-sb**: the full Shifting Bottleneck;
- **team-descent**: plus the token race;
- **team** and **solo**: plus the tabu auction.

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

## 10. Exercises

1. **Exact one-machine solving.** Schrage's rule is a heuristic for the one-machine
   problem; Carlier's branch and bound solves it exactly, and is what Adams, Balas and
   Zawack used. Without recursion you'll need an explicit stack in a fact: one rule pops
   a node, another pushes its children. Does it help? (In the Python prototype, exact
   subproblems were better on some instances and worse on ft06.)
2. **A richer neighbourhood.** Nowicki and Smutnicki's N5 only swaps the first two or
   last two operations of each critical block. Change `critical_swaps` and compare
   iterations to the optimum.
3. **Several moves per iteration.** Two machines whose moves touch disjoint parts of the
   critical path could both commit in one auction round. What must the coordinator check
   first?
4. **A dead machine.** Make one machine agent stop answering. Which phases hang? Use
   leases (`renew`, see [`docs/linda.md`](../linda.md)) so the coordinator notices, and
   let another agent take the machine over with an `Owns` fact.
