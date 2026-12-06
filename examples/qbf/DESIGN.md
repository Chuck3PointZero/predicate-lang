# QBF with cooperating `.pred` agents: design

Written before implementation. Changes made while building are listed at the end
(§7), not edited in, so the original plan can be compared with what was built.

The problem: decide a prenex-CNF QBF Φ = Q₁X₁ … QₙXₙ . φ (QDIMACS), return TRUE or
FALSE, and give a certificate an independent checker can verify. FALSE is certified by a
Q-resolution refutation (clauses, ∀-reduction, ending in the empty clause). TRUE is
certified by a cube-resolution proof (model cubes, consensus, ∃-reduction, ending in the
empty cube).

## 1. The agents

All agents are `.pred` programs, one engine each. They coordinate only through a Linda
space: the `.pred` tuple space of the Linda service (`linda/space`, then in `examples/linda`), extended so that **a tuple type (its
first field) belongs to the first agent that writes it**. The space rejects that type
from anyone else. A host scheduler moves Ops and notifications between the agents and the
space in a fixed round-robin order. It holds no solver logic.

| Agent | Responsibility | Writes (`out`) | Reads (`rd`, via `event` subscriptions with rd semantics) | Takes (`in`) |
|---|---|---|---|---|
| **Coordinator** | Publishes the instance; turns a checked final proof into the answer; tells everyone to stop | `formula` (nvars, prefix, nclauses), `clause.m` (id, literals), `answer` (value, producer, proof id), `stop` | `result.*`, `ok` | none |
| **Prover** (searcher, ∃ side) | Game-tree search (QDLL with clause and cube learning) whose **∃ moves are its own**: values that satisfy the most clauses. Its ∀ moves are borrowed from the Adversary's current line when hints are on. | `lemma.P` (id, kind, literals, derivation), `move.P` (level, var, value: its current ∃ moves), `result.P` (value, proof id) | `formula`, `clause.m`, `ok` (its own lemmas always; others' per switch), `move.A` (hints), `stop` | its own `move.P` tuples, on backtrack below their level |
| **Adversary** (searcher, ∀ side) | The same search, mirrored: its **∀ moves are its own** (values that falsify the most clauses), its ∃ moves borrowed from the Prover's line | `lemma.A`, `move.A` (its current ∀ moves), `result.A` | as the Prover, with `move.P` | its own `move.A` tuples |
| **Checker** | Replays every lemma's derivation against Φ and earlier confirmed lemmas. Confirms or rejects it. | `ok` (producer, id, kind, literals), `bad` (producer, id, reason) | `formula`, `clause.m`, `lemma.*` | none |

The single-agent **baseline** is one searcher, **Solo**, that plays both sides with its
own heuristics, plus the Checker and Coordinator. Even its own lemmas go through the
Checker before reuse. The constraint applies to everyone, so the baseline pays the
same checking cost as the team.

### The searcher's algorithm

The searcher is the same `.pred` program in every role. Its persona is an input fact.

- **Decisions in prefix order.** The *frontier* is the outermost quantifier block with an
  unassigned variable, and decisions are taken only there. Unit propagation is also
  restricted to the frontier:
  - an existential literal is forced by a clause with no true literal and every other
    existential literal false;
  - a universal literal is forced, dually, by a learned cube.

  Because the trail is always prefix-ordered, unassigned universals in a clause are
  always reducible. So "falsified" simplifies to *no true literal and every existential
  literal false*. Dually, a cube *hits* when it has no false literal and every
  universal literal is true.
- **Certificates.** Every node returns a certificate. A FALSE node returns a clause,
  derived by Q-resolution and ∀-reduction, that is false under the node's assignment. A
  TRUE node returns a cube, derived by consensus and ∃-reduction, that is true under it.
  Leaves use:
  - a falsified matrix or learned clause;
  - a hit learned cube;
  - when every matrix clause is satisfied, a *model cube* (one true literal per clause).

  Going up one level, the certificate first eliminates that level's propagated literals.
  Clause certificates are resolved with the reason clauses, latest first; cube
  certificates are combined by consensus with the reason cubes. Then the decision
  variable `d` is handled:

  | certificate | `d` is | phase | action |
  |---|---|---|---|
  | does not mention `d` | either | either | the node is decided without exploring `d`'s other value: pass it up (backjump) |
  | clause | ∀ | either | ∀-reduce away `d`: the Adversary's choice wins |
  | clause | ∃ | first | publish it as a lemma; try the other value |
  | clause | ∃ | second | resolve with the first-branch clause on `d` |
  | cube | ∃ | either | ∃-reduce away `d`: the Prover's choice wins |
  | cube | ∀ | first | publish it; try the other value |
  | cube | ∀ | second | consensus with the first-branch cube on `d` |

  At the root the certificate is the empty clause (FALSE) or the empty cube (TRUE).
  Prefix order guarantees that no step needs a tautological resolvent or a clashing
  consensus. The Checker re-verifies every step anyway.
- **Learned knowledge** enters the searcher's clause or cube base only when an `ok` tuple
  confirms it. From then on it propagates, conflicts and hits like any other clause or
  cube.

## 2. Why this decomposition, for QBF in particular

A SAT portfolio's members all learn the same kind of knowledge: clauses. A QBF search
learns two kinds with opposite uses.

- **Clauses** record where the **∀ side wins**. They prune *∃ moves*: an existential
  literal is forced, or a branch is closed, without search.
- **Cubes** record where the **∃ side wins**. They prune *∀ moves*: a universal literal
  is forced, or a whole ∀ subtree is closed.

An agent that hunts for ∃ wins (the Prover) produces *clauses as the residue of its
failures*: each line it cannot win becomes a clause. An agent that hunts for ∀ wins (the
Adversary) produces *cubes* from its failures. Each side's failures are exactly what the
other side needs to skip hopeless moves. Splitting by game role makes the two kinds of
knowledge flow toward the agent that benefits. That is different from cutting a
sequential solver into subtrees.

The game also suggests a second, cheaper kind of help: **move hints**. To prove TRUE, the
Prover must beat *every* ∀ move, and it reaches a refutation fastest if it meets the
strongest ∀ moves first. The Adversary's current line is, by construction, its best
attempt at those moves. Playing the ∀ side with the Adversary's published moves is a
counterexample-guided ordering, and mirrored for the Adversary. Hints change only the
order of exploration, never what is concluded.

Expected effect by instance type:
- On TRUE instances the Prover should lead, helped by cubes from the Adversary's failed
  refutations.
- On FALSE instances the Adversary should lead, helped by the Prover's clauses.
- The portfolio alone already covers "which side is easy". Sharing and hints are
  measured separately to see whether they add more than that.

## 3. The game structure, and why sharing is safe

- **The ∃ side** is played by each searcher's ∃ decisions and by clause-driven
  propagation. The Prover's ∃ policy is the strong one.
- **The ∀ side** is played by ∀ decisions and cube-driven propagation. The Adversary's ∀
  policy is the strong one.
- Every searcher still plays both sides in its own tree, because a proof needs both:
  TRUE needs every ∀ move answered, and FALSE needs every ∃ move refuted.

**Safety.** A confirmed clause C is derived from φ by Q-resolution with ∀-reduction, so
Φ ≡ Φ ∧ C. A confirmed cube K is derived from model cubes by consensus with
∃-reduction, so Φ ≡ Φ ∨ K. Either kind of addition preserves the truth value of Φ, under
the same prefix, in *any* search state of *any* agent. The Prover can use the
Adversary's clauses, and the Adversary the Prover's cubes, without knowing how they were
found. Nothing becomes usable until the Checker, which is not its producer, has
replayed its derivation. Hints are advisory: a stale or wrong hint changes the order of
exploration but not what is concluded.

## 4. Tuples and constraints

- **One writer per type.** Types are `formula`, `clause.m`, `lemma.<agent>`,
  `move.<agent>`, `result.<agent>`, `ok`, `bad`, `answer` and `stop`. The space enforces
  ownership (first writer claims the type). A test shows an impostor `out` being
  refused.
- **Replayable derivations.** A lemma tuple carries its derivation: a start (a matrix
  clause id, a confirmed lemma id, or `model:<literals>`) followed by `(antecedent,
  pivot)` steps, with reduction applied after each step. The Checker replays exactly
  this.
- **Checked before use.** Searchers add a lemma to their clause or cube base only on
  receiving its `ok`.
- **Level-tagged tuples are withdrawn.** `move.<agent>` tuples carry their decision
  level. On backtracking below that level, the owner takes them back with `in`.
  Learned lemmas and `ok` tuples are never withdrawn.
- **Determinism.** Each `.pred` engine is deterministic given its input sequence (spec
  §13.4), and the scheduler runs agents and the space in a fixed order. The same tuple log
  therefore gives the same tuples. A test re-runs an agent from its recorded inbound log
  and compares its outbound tuples, and whole runs are compared by hash.
- **Reasoning in rules.** Propagation, conflict and hit detection, decisions,
  certificate construction, lemma checking, and the answer are all `.pred` rules and
  functions. The host parses QDIMACS, schedules, enforces limits, and records metrics.

## 5. Switches

Every cooperative feature can be turned on or off on its own:

| Switch | Effect |
|---|---|
| `agents` | `solo` (baseline) or `pa` (Prover + Adversary: a portfolio, the first checked proof wins) |
| `share_clauses` | searchers adopt *other* agents' confirmed clauses |
| `share_cubes` | searchers adopt other agents' confirmed cubes |
| `hints` | searchers publish their own-side moves and play the other side with the partner's |

Planned configurations: **solo**, **pa** (portfolio only), **pa+clauses**, **pa+cubes**,
**pa+hints**, and **full** (all on).

## 6. Expected overhead and failure, and how it is detected

| Risk | Detection |
|---|---|
| **Confirmation latency.** A lemma becomes usable one or more scheduling rounds after it is derived, even for its own producer. | rounds from `lemma` to `ok`; Solo with and without the Checker in the path (the "trusted" variant is a reference only, not a valid configuration) |
| **Checker bottleneck.** Lemma rate × derivation length. | Checker backlog per round; the Checker's share of CPU |
| **Lemma flooding.** Shared lemmas make every propagation slower. | time per decision versus base size; a cap on shared lemma length |
| **Duplicate work.** Two searchers exploring the same subtrees. | total decisions versus Solo; the speedup in the simulated parallel time (the sum over rounds of the slowest agent) |
| **Stale hints.** | share of decisions that took a hint; hints withdrawn per backtrack |
| **Space overhead.** Every tuple is one engine hook on the space. | time spent in the space versus in agents |
| **Wrong answers.** | every result ≤ 20 variables against brute-force expansion; every final proof replayed by an independent Python checker; a fault-injection test where a corrupted lemma must be rejected and unused |
| **Nondeterminism.** | replay test (§4) |
| **Stalls.** All agents idle with no answer. | the scheduler stops with an error after a round with no progress |

## 7. Changes made during implementation

| Planned | Built | Why |
|---|---|---|
| The space enforces one writer per type by giving a type to the first agent that writes it | Ownership is opt-in: a `claim` operation. Every QBF agent claims all its types before anything else; unclaimed types stay shared. | First-writer ownership would break ordinary Linda use: the bag-of-tasks example has several workers writing `result` tuples. |
| Lemma tuples carry literals and derivations | The same, but as strings (`"1 -3 5"`, `"m3\|P:7@4\|…"`); `split` and `join` were added to the language to parse them | Linda tuple fields are scalars |
| Every node's certificate is a lemma | Only certificates that cause a flip, and the final one, are published. The steps in between are folded into the derivation of the next published lemma. | One lemma per flip is what other agents can use; publishing every climb step multiplied the Checker's work without adding usable knowledge |
| (unplanned) | Strict salience bands in the searcher: derived state (`sense`) above conflicts and certificates (`guard`), above propagation (`obligation`), above decisions (`procedure`) | The first FALSE sanity instance broke an invariant, and the guard rule caught it: `decide` fired on a frontier that truth maintenance had not finished computing |
| (unplanned) | Model cubes cover each clause with a true *existential* literal when there is one (innermost first) | ∃-reduction then removes it, so cubes stay small. On a 40-variable ∀∃ instance this took the search from 1,878 decisions to 56. |
| (unplanned) | Engine: focus changes use the CLIPS C API instead of `eval`; the host continues a budget-limited run instead of pushing focus again | `eval` parses through a router that calls back into Python for every character (55% of run time); re-pushing focus made the focus stack grow every step |
| (unplanned) | The space runs on a logical clock (always 0) | Leases must not depend on wall time, or replay is not exact |
| (unplanned) | The Coordinator subscribes only to confirmations of *empty* lemmas (`("ok", ?, ?, ?, "")`) | It needs no others; subscribing to all of them doubled its traffic |
| A cap on shared lemma length, as a mitigation for flooding | Not built | Lemma counts stayed small (see `REPORT.md`): flooding never showed up as a cost |
| QBFLIB / QBFEVAL subset | Crafted families from the proof-complexity literature (KBKF, QPARITY, EQ) and their negations, generated from their definitions | qbflib.org is blocked by this environment's network policy (proxy 403) |
