# Part 3: Deciding QBF with cooperating agents

Part 2 was one program searching alone. This part is a team: several `.pred` programs,
each its own engine, that coordinate only through a shared **Linda tuple space**. Together
they decide quantified Boolean formulas and prove every answer. The code is in
[`examples/qbf`](../../examples/qbf/). Its design document,
[`DESIGN.md`](../../examples/qbf/DESIGN.md), and its measurements,
[`REPORT.md`](../../examples/qbf/REPORT.md), go deeper than this walkthrough.

You will see:
- how agents talk through a space (`out`, `event`, `in`, `claim`);
- how a search engine is written as rules, with truth maintenance doing the undo;
- certificates that climb a search tree;
- an agent that checks another's work before anyone may use it;
- what a salience mistake looks like, and how a guard rule catches it.

## 1. The problem: a game with a proof

A QBF in prenex CNF looks like `∃y ∀x . (x ∨ y) ∧ (¬x ∨ ¬y)`. Read it as a game. A
Prover sets the ∃ variables and wants the clauses true; an Adversary sets the ∀ variables
and wants one false; they move in prefix order. The formula is TRUE exactly when the
Prover has a winning strategy.

Here the Prover must pick `y` before seeing `x`, and whatever it picks, the Adversary
picks `x = y` and falsifies a clause, so the formula is FALSE. Swap the prefix to
`∀x ∃y` and the Prover answers `y = ¬x`: TRUE. A solver for this is a game-tree search,
not a search for one assignment.

Every answer comes with a **certificate** that a separate checker replays:

- **FALSE: a Q-resolution refutation.** Clauses are combined by resolution on an
  existential variable, and *∀-reduction* drops a universal literal that is inner to every
  existential literal of its clause. The chain must end in the empty clause.
- **TRUE: a cube-resolution proof.** This is the dual. It starts from *model cubes*
  (sets of literals that satisfy every clause), combines cubes by consensus on a universal
  variable, applies *∃-reduction*, and must end in the empty cube.

## 2. The team and the space

| agent | job | writes |
|---|---|---|
| Coordinator | publishes the instance; turns a checked proof into the answer | `formula`, `clause.m`, `answer`, `stop` |
| Prover (P) | searches, with strong ∃ moves | `lemma.P`, `move.P`, `result.P` |
| Adversary (A) | searches, with strong ∀ moves | `lemma.A`, `move.A`, `result.A` |
| Checker (K) | replays every lemma's derivation | `ok`, `bad` |

The space is the [Linda service](../linda.md) (`linda/`), whose tuple space is itself a `.pred` program. The
agents use four of its operations:

- **`claim(type)`.** "This tuple type is mine." Afterwards the space refuses that type
  from anyone else. Every agent claims its types first, so a Prover cannot forge the
  Checker's confirmations.
- **`out(tuple)`.** Store a tuple.
- **`event(pattern)`.** Subscribe with *rd semantics*: every matching tuple, existing and
  future, is delivered as a copy. This is how an agent reads all the clauses, or all the
  confirmations, without taking them.
- **`in(tuple)`.** Take a tuple. Agents use it to withdraw their level-tagged `move`
  tuples when they backtrack.

Inside a `.pred` agent, talking to the space is just asserting facts. The host turns an
`Op` fact into a request and delivers answers back as `Reply` and `Event` facts:

```pred
template Op: state, output {
  tag:      str
  op:       str                                   ## claim | out | in | event | ...
  fields:   list[tuple[str, str]] = []
  lease:    int = 0
  existing: bool = true
}

rule searcher_start
  salience sense
when
  Role(name: "searcher")
  Me(name: me)
  not Started(role: "searcher")
then
  assert Started(role: "searcher") keep
  assert Op(tag: "claim", op: "claim", fields: [s_f("lemma." + me)]) keep
  …
  assert Op(tag: "sub", op: "event", lease: FOREVER, fields: [s_f("clause.m"), any_i(), any_s()]) keep
  …
end
```

A deterministic scheduler steps the agents and the space round-robin. Each agent's
engine is deterministic given its inputs, so the same tuple log always gives the same
tuples. One test replays every agent from its recorded inbound log and compares what it
sends.

## 3. A real run

The FALSE sanity instance, with variables numbered `x = 1` (∀) and `y = 2` (∃):

```
$ (in Python) qbf_run.solve(sanity_false, "full")
answer FALSE by P   proof P:1   checked True   rounds 4
```

These are all the tuples in the space at the end, in arrival order:

```
 5 formula   2 2 "a e" "1 0"            nvars, nclauses, quantifier and block of each variable
 9 clause.m  1 "-1 -2"
10 clause.m  0 "1 2"
31 lemma.P   P 1 clause "" "m0|m1@2"    the Prover's proof: the empty clause, and how
32 result.P  P FALSE P:1
33 lemma.A   A 1 clause "" "m0|m1@2"    the Adversary found the same proof independently
34 result.A  A FALSE A:1
35 ok        P P:1 clause ""            the Checker replayed both
36 ok        A A:1 clause ""
37 answer    FALSE P P:1                the Coordinator answers from the first checked proof
38 stop
```

Read the derivation `m0|m1@2` as the Checker does:

1. Start with clause `m0 = (x ∨ y)` and ∀-reduce. `x` is universal and inner to every
   existential literal (`y` is outer), so it goes: `(y)`.
2. Resolve with `m1 = (¬x ∨ ¬y)` on pivot `2`. That gives `(¬x)`, which ∀-reduces to the
   empty clause.

On the TRUE instance (`∀x ∃y`) the proof is two cubes:

```
S:1  cube  "-1"  "model:-1,2"          x=0, y=1 satisfies both clauses; ∃-reduce drops y: (¬x)
S:2  cube  ""    "model:-2,1|S:1@1"    x=1, y=0 reduces to (x); consensus with S:1 on x: empty
```

## 4. A search engine written as rules

The searcher (`agents/rules/searcher.pred`) is one program in three personas: Solo,
Prover and Adversary. Its parts follow.

**Clauses as facts, so the matcher can join on variables.** Each clause is a `Clause`
fact, and each of its literals a `Lit` fact. The assignment is a set of `Assign` facts.
What the assignment *implies* is derived by short, logically supported rules:

```pred
rule clause_true
  salience sense
when
  Assign(v: v, val: x)
  Lit(c: c, v: v, pos: x)
then
  assert TrueIn(c: c)
end
```

When the search backtracks, it only retracts `Assign` facts. Truth maintenance withdraws
every derived `TrueIn`, `FalseLit` and frontier fact for free. This is Part 1's §4, doing
a solver's undo.

**The frontier.** Decisions follow the prefix: only variables of the outermost block with
something unassigned may be decided.

```pred
rule frontier
  salience sense
when
  Open(b: b)
  not Open(b: < b)
then
  assert Frontier(b: b)
end
```

Minimum by negation again. Because the trail is always prefix-ordered, the QBF rules stay
simple:
- a clause is **falsified** when no literal is true and every existential literal is
  false (its unassigned universals are reducible);
- it **forces** an existential literal of the frontier when every other existential
  literal is false.

```pred
rule conflict
  salience guard
when
  Clause(id: c, lits: ls, origin: o)
  not TrueIn(c: c)
  not {
    Lit(c: c, v: v, q: "e")
    not FalseLit(c: c, v: v)
  }
  md = Mode(m: "search")
  Formula(qs: qs, bs: bs)
then
  modify md(m: "analyze")
  assert Cert(kind: "clause", lits: reduce(ls, "clause", qs, bs), deriv: c) keep
  …
end
```

The nested `not { Lit … not FalseLit … }` reads "there is no existential literal that is
not false". Cubes have mirror rules: a learned cube *hits* when no literal is false and
every universal literal is true, and it forces a universal. When every matrix clause is
true, a model cube is built from one true literal per clause.

**Control facts go last.** `Mode` and `Trail` change at every conflict and every
assignment, so they come *after* the clause patterns. The matcher keeps the clause part of
each rule up to date incrementally. A change to `Mode` then only re-joins the few partial
matches that reach the end of the rule. Placed first, the same change would rebuild the
whole network.

## 5. Certificates climb the tree

At a leaf the searcher holds a certificate (`Cert`): a clause false under the current
assignment, or a cube true under it. It carries the certificate up one level at a time:

1. **Eliminate the level's propagated literals.** A clause certificate is resolved with
   their reason clauses, latest first; a cube certificate is combined by consensus with
   their reason cubes. This is a pure function, `eliminate`, that also extends the
   derivation string.
2. **Act on the level's decision variable** `d`:

| certificate | `d` | phase | action |
|---|---|---|---|
| doesn't mention `d` | any | any | the node is decided without trying `d`'s other value: backjump |
| clause | ∃ | first value | publish it as a lemma; try the other value |
| clause | ∃ | second value | resolve with the first value's clause on `d` |
| cube | ∀ | first / second | the same with consensus |

Each row is a rule, and the outcome is computed in the `when` part with `let`:

```pred
rule climb_flip
  salience guard
when
  c = Cert(kind: k, lits: x, deriv: d)
  Level(n: n, v: dv, q: q, phase: ph, val: val)
  not Level(n: > n)
  not Undo()
  Mode(m: "analyze")
  …
  let r = eliminate(x, d, k, [e for e in es if e.1 == n and e.3 != "decision"], qs, bs)
  check outcome(k, r.0, dv, q, ph) == "flip"
then
  retract c
  modify ct(lemmas: cnt + 1)
  assert Op(tag: "lemma", op: "out",
            fields: [s_f("lemma." + me), s_f(me), i_f(cnt + 1), s_f(k), s_f(show_lits(r.0)), s_f(r.1)]) keep
  assert Flip(n: n, v: dv, q: q, val: not val, c1: r.0, c1id: me + ":" + str(cnt + 1)) keep
  assert Undo(to: n - 1) keep
end
```

The two missing combinations, a clause meeting a universal decision and a cube meeting an
existential one, never reach a decision rule: reduction has already removed the variable.
If one ever did, an invariant would be broken, and a `climb_stuck` rule marks the agent
broken instead of letting it answer.

## 6. Knowledge is checked before anyone uses it

A published lemma is only *published*. Nobody may use it, not even its producer, until
the Checker has replayed its derivation. The Checker does this step by step: each step
joins on the antecedent's id, so looking up a lemma is a hashed join, not a scan:

```pred
rule step
when
  p = Pending(i: i & > 0, kind: k, x: x, want: w, pivot: v, steps: st)
  check i < len(st)
  Known(id: w, kind: k, lits: ls)
  Formula(qs: qs, bs: bs)
  check valid_step(x, ls, v, k, qs)
then
  modify p(i: i + 1, x: reduce(resolve(x, ls, v), k, qs, bs), want: want_at(st, i + 1),
           pivot: pivot_at(st, i + 1))
end
```

On success it writes `("ok", producer, id, kind, literals)`. Searchers subscribe to `ok`,
and only then add the lemma to their clause or cube base. The base is also where the
cooperation switches act: `share_clauses` and `share_cubes` decide whether a searcher
adopts *other* agents' confirmed lemmas.

Why sharing is safe:
- A confirmed clause is implied by the formula.
- A confirmed cube implies it.

Neither fact depends on who found the lemma or how. So any agent can use any confirmed
lemma at any point of its own search, and nothing an agent shares can push another to a
wrong answer. A test proves the safety net works: a forged lemma claiming the empty clause
is rejected with `bad` and never adopted.

## 7. Two lessons from building it

**A salience band is part of correctness.** The first version put the frontier and
derived-state rules in the same band as `decide`. On the very first FALSE instance, the
frontier was briefly wrong while truth maintenance was still catching up. `Open(1)`
existed before `Open(0)` had been derived, so `decide` picked the universal `x` before
the existential `y`. The guard rule `climb_stuck` caught the broken invariant and stopped
the run. The fix was strict bands:
- derived state in `sense`;
- conflicts and certificates in `guard`;
- propagation in `obligation`;
- decisions in `procedure`.

The language and runtime behaved exactly as specified. The program broke the
convention that derivations go in `sense`, and nothing warned. Lint `L0504` now does. On
the original searcher it reports:

```
warning[L0504]: searcher.decide can act on Frontier while it is wrong: frontier derives it
                from the absence of Open, which open_block may not have derived yet
```

It flags `decide`, and also both propagation rules, which had the same latent hazard.

**The shape of a learned cube decides everything.** A model cube needs one true literal
per clause. Picking the *earliest-assigned* one fills cubes with universal literals, and
such cubes rarely match again. Picking an existential literal where possible lets
∃-reduction remove it, so the cubes stay small. On one 40-variable instance this took the
search from 1,878 decisions to 56. It is a one-line change in a pure function, `cover`.

## 8. Running it yourself

```sh
python examples/qbf/host/qbf_run.py examples/qbf/instances/small/sanity-EA-false.qdimacs --config full --brute
python -m pytest tests/test_qbf.py
```

Configurations switch the cooperative features on one at a time:

| config | what runs |
|---|---|
| `solo` | the baseline: one searcher |
| `pa` | Prover and Adversary, sharing nothing |
| `pa+clauses`, `pa+cubes`, `pa+hints` | the pair, with one feature on |
| `full` | the pair, with everything on |

[`REPORT.md`](../../examples/qbf/REPORT.md) has the measurements (1,099 runs, none wrong).
In short:
- **Crafted families.** Clause sharing solves two instances the single agent cannot, and
  is 1.42× faster in simulated parallel time.
- **Random instances.** Move hints carry the team: they lift the plain portfolio from 49
  to 55 solved, the baseline's count.
- **Which feature helps depends on whether the two agents' lines overlap.** Shared cubes
  are heavily used on crafted families, where moves are forced, and almost never on random
  ones.
- **Checking costs one scheduling round per lemma,** 7 to 17% on hard instances.

## What to take away

- **Agents coordinate through tuples alone.** A `claim` makes a tuple type
  single-writer, and an `event` subscription is "read everything, now and later".
- **Search state is facts.** The undo is truth maintenance, and control facts go last in
  a rule.
- **Certificates make a search's answer checkable.** A separate checker makes shared
  knowledge safe.
- **Salience bands and small pure functions decide correctness and speed** more than
  cleverness in the rules does.

## Exercises

1. **Watch the game.** Run `pa+hints` on a small instance and print each agent's `move`
   tuples as they arrive (the scheduler's `notify` method is the place). Do the Prover's
   ∀ decisions follow the Adversary's line?
2. **Break the Checker on purpose.** In `tests/test_qbf.py`, change the forged lemma to a
   *valid* derivation of a non-empty clause. What happens to it, and does anyone adopt it?
3. **A better persona.** The Prover picks ∃ values by majority polarity. Try "the polarity
   that satisfies the most still-unsatisfied clauses". You will need a derived count, or a
   function over the clause list. Run the correctness gate (`qbf_bench.py --set small`)
   before you measure anything.
