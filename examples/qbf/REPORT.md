# QBF with cooperating `.pred` agents: report

All three instance sets were run with all seven configurations: 1,099 runs, at 600 s and
4 GB each. The design is in [`DESIGN.md`](DESIGN.md). In short:
- a **Prover** (strong ∃ moves) and an **Adversary** (strong ∀ moves) each run a QDLL
  game-tree search with clause and cube learning;
- a **Checker** replays every learned lemma before anyone may use it;
- a **Coordinator** turns a checked empty lemma into the answer;
- all coordination goes through the `.pred` Linda space, stepped by a deterministic
  scheduler.

## Summary

- **No wrong answer, ever.** Every answer in all 1,099 runs carries a certificate that an
  independent checker replayed. Every answer on ≤ 20 variables matches brute force, and
  no two configurations ever disagree.
- **Did cooperation solve new instances?** On the crafted families, yes. `pa+clauses`
  solves `eq-9` and `kbkf-3-neg`, which the baseline does not, and it is the best
  configuration there: 30 solved, and 1.42× the baseline's speed in simulated parallel
  time. On random instances, no: the best team configurations match the baseline's 55
  solved but are slower.
- **Which feature helps depends on the instance family.**
  - On random QBF, **move hints** do the work. Hints alone turn the portfolio's 49 solved
    into 55 and cut its parallel time from 1,114 s to 420 s.
  - On crafted families, **lemma sharing** does. Clause sharing is the best single
    feature, and cube sharing is the best on the TRUE families.
  - Each feature alone can also hurt. Cube sharing on random instances loses 11
    instances, and hints on crafted families cost up to 27%.
- **Checking costs a little.** Waiting for confirmation costs about 1.07× (structured)
  to 1.17× (scaling) against a variant that trusts its own lemmas.
- **Linda overhead** is under 1.5% of wall time, except hint traffic, which costs 8 to 13%
  on the scaling set.

## 1. Setup

| | |
|---|---|
| Machine | 4-core Xeon 2.8 GHz, 15 GB RAM; three runs at a time |
| Limits per run | 600 s wall clock, 4 GB address space (`RLIMIT_AS`) |
| Small set | 62 instances, ≤ 20 variables: random 2QBF (∀∃, ∃∀) and 3QBF (∃∀∃, ∀∃∀) near their TRUE/FALSE transitions, plus the sanity pair |
| Scaling set | 60 random QBF with 1 to 5 alternations, innermost block ∃. Odd depths (starting with ∀): 150 and 250 variables, clause ratios 1.2 and 1.4. Even depths: 80 and 120 variables, ratios 1.6 and 2.0. 3 seeds each. Sizes were calibrated so each depth spans easy to beyond the baseline. |
| Structured set | 35 crafted instances: KBKF(t) for t = 2..9, QPARITY(n) for n = 2..9, EQ(n) for n = 2..10 (FALSE, needing long Q-resolution proofs), and their negations for the three or four smallest sizes (TRUE, Tseitin-encoded). QBFLIB was unreachable: the network policy blocks qbflib.org. |
| Configurations | `solo` (one searcher, the baseline); `pa` (Prover + Adversary portfolio); `pa+clauses`, `pa+cubes`, `pa+hints` (one cooperative feature each); `full` (all three); `solo-trusted` (reference only: uses its own lemmas before they are checked) |

**Two times are reported.** *Wall* is what this implementation takes: the scheduler runs
the agents one after another in one process. *Parallel* is the simulated time with each
agent on its own core: the sum over scheduling rounds of the slowest agent's step. The
time limit applies to wall time, which **handicaps every two-searcher configuration**:
each of its searchers gets roughly half the CPU that `solo`'s one searcher gets. "Solved"
counts runs answered within the limit with a checked certificate.

## 2. Correctness

Every result on instances with ≤ 20 variables was checked against brute-force expansion
before any other experiment, and again after every change to the agents.

| set | runs | answered | wrong | answered without a checked certificate | configurations disagreeing on an instance |
|---|---|---|---|---|---|
| small (gate) | 434 | 434 | 0 | 0 | 0 |
| scaling | 420 | 356 | 0 | 0 | 0 |
| structured | 245 | 200 | 0 (brute force where ≤ 20 variables) | 0 | 0 |

The certificates were replayed by `qbf_tools.check_proof`, which shares no code with the
agents. During development, invariant guards in the `.pred` rules stopped two runs before
they could answer, and both bugs were fixed before any data was taken (§5). Since then,
lint `L0504` warns about the first bug's cause.

`tests/test_qbf.py` (15 tests) adds:
- a forged lemma claiming the empty clause: rejected (`bad`), never adopted, answer still
  correct;
- an impostor writing another agent's tuple type: refused by the space;
- the same tuple log gives the same tuples (whole-run hash, and every agent replayed from
  its recorded inbound log);
- level-tagged move tuples withdrawn on backtrack.

## 3. Comparison

"Wall" and "parallel" are totals over the instances every configuration solved. "Work
from others' tuples" is the share of the searchers' useful events (conflicts, cube hits,
propagations, decisions) caused by another agent's confirmed lemma or move hint.

### Small set (62 instances, all solved by every configuration)

| configuration | solved | wall s | parallel s | space s | lemmas confirmed | rejected | work from others' tuples |
|---|---|---|---|---|---|---|---|
| solo | 62 | 8.9 | 6.2 | 2.7 | 167 | 0% | 0% |
| pa | 62 | 17.3 | 9.2 | 3.9 | 457 | 0% | 0% |
| pa+clauses | 62 | 17.2 | 8.9 | 4.0 | 433 | 0% | 0.7% |
| pa+cubes | 62 | 18.4 | 9.3 | 4.3 | 438 | 0% | 0.6% |
| pa+hints | 62 | 19.3 | 9.7 | 5.8 | 399 | 0% | 14.4% |
| full | 62 | 17.8 | 8.6 | 5.3 | 381 | 0% | 14.9% |
| solo-trusted (reference) | 62 | 9.0 | 6.3 | 2.7 | 162 | 0% | 0% |

### Scaling set (60 instances; 38 solved by every configuration)

| configuration | solved | TRUE | FALSE | wall s | parallel s | space s | lemmas confirmed | rejected | work from others' tuples | parallel speedup vs solo (geo. mean) |
|---|---|---|---|---|---|---|---|---|---|---|
| solo | **55** | 10 | 45 | 393 | 374 | 11 | 3,298 | 0% | 0% | 1.00 |
| pa | 49 | 8 | 41 | 1,980 | 1,114 | 18 | 9,496 | 0% | 0% | 0.48 |
| pa+clauses | 51 | 8 | 43 | 1,314 | 744 | 16 | 8,473 | 0% | 0.4% | 0.60 |
| pa+cubes | 38 | 7 | 31 | 2,927 | 1,830 | 18 | 9,613 | 0% | 0.0% | 0.36 |
| pa+hints | **55** | 10 | 45 | 746 | 420 | 126 | 5,925 | 0% | 33.1% | 0.74 |
| full | 53 | 10 | 43 | 739 | 412 | 112 | 5,102 | 0% | 34.8% | 0.74 |
| solo-trusted (reference) | 55 | 10 | 45 | 314 | 297 | 10 | 3,442 | 0% | 0% | 1.17 |

Instances solved by a configuration but not by `solo`: only `full` on `alt2-n120-r2.0-s2`.
`full` also lost three instances that `solo` solves. Four instances were solved by no
configuration.

### Structured set (35 instances; 26 solved by every configuration)

| configuration | solved | TRUE | FALSE | wall s | parallel s | space s | lemmas confirmed | rejected | work from others' tuples | parallel speedup vs solo (geo. mean) |
|---|---|---|---|---|---|---|---|---|---|---|
| solo | 28 | 7 | 21 | 451 | 442 | 5 | 6,154 | 0% | 0% | 1.00 |
| pa | 29 | 8 | 21 | 726 | 377 | 11 | 12,234 | 0% | 0% | 0.93 |
| pa+clauses | **30** | 8 | 22 | 518 | 265 | 8 | 9,387 | 0% | 0.2% | **1.42** |
| pa+cubes | 27 | 8 | 19 | 432 | 218 | 9 | 10,281 | 0% | 6.6% | 1.07 |
| pa+hints | 29 | 8 | 21 | 810 | 427 | 25 | 12,074 | 0% | 5.6% | 0.76 |
| full | 28 | 7 | 21 | 354 | 179 | 14 | 8,110 | 0% | 13.1% | 1.08 |
| solo-trusted (reference) | 29 | 7 | 22 | 347 | 339 | 5 | 6,306 | 0% | 0% | 1.07 |

Instances solved by a configuration but not by `solo`:
- `kbkf-3-neg` (TRUE): by `pa`, `pa+clauses`, `pa+cubes` and `pa+hints`;
- `eq-9` (FALSE): by `pa+clauses` (and by the reference `solo-trusted`).

`pa+cubes` lost `kbkf-8` and `qparity-8`. Five instances were solved by no
configuration.

### How shared knowledge was used (totals over each set)

| set | configuration | Prover: foreign lemmas adopted / used | Adversary: adopted / used | decisions taken from hints, P / A |
|---|---|---|---|---|
| scaling | pa+clauses | 4,197 / 672 | 836 / 1,351 | none |
| scaling | pa+cubes | 198 / 1 | 4,877 / 6 | none |
| scaling | pa+hints | none | none | 110,442 of 150,771 / 29,818 of 156,073 |
| scaling | full | 2,612 / 2,049 | 2,488 / 2,327 | 94,317 of 129,981 / 24,303 of 124,688 |
| structured | pa+clauses | 1,837 / 221 | 2,691 / 67 | none |
| structured | pa+cubes | 2,346 / 4,528 | 1,674 / 4,555 | none |
| structured | pa+hints | none | none | 4,977 of 9,550 / 4,329 of 14,160 |
| structured | full | 4,010 / 2,273 | 4,100 / 5,903 | 3,360 of 6,672 / 2,858 of 6,849 |

"Used" counts conflicts, hits and propagations whose reason was the foreign lemma. A
lemma can be used many times, so "used" can exceed "adopted".

## 4. Analysis

### Did cooperation solve new instances, or only the same ones faster?

- **Crafted families: new instances, and faster.** `pa+clauses` solved `eq-9` and
  `kbkf-3-neg`, which the baseline cannot solve in 600 s. It was 1.42× faster in parallel
  time (geometric mean over the 26 instances everyone solved). Totals on those instances:
  265 s against `solo`'s 442 s in parallel time, but 518 s against 451 s in wall time,
  because this implementation runs both searchers on one core. `kbkf-3-neg` is also solved by the plain
  portfolio, so for that one the Prover's persona is enough. `eq-9` needs the shared
  clauses.
- **Random instances: neither.** The best configurations, `pa+hints` (55) and `full`
  (53), match or nearly match `solo` (55). In parallel time they reach 0.74 of `solo`'s
  speed, and in this single-process implementation about half. One instance,
  `alt2-n120-r2.0-s2`, is solved only by `full`.
- **Against the plain portfolio** cooperation always pays on random instances. Hints take
  the pair from 49 to 55 solved and from 1,114 s to 420 s of parallel time.

### Which feature does what, and why it depends on the family

- **Move hints** (random instances: large gain; crafted: a loss). With hints, each
  searcher plays its weak side with the partner's current moves, so the Prover meets the
  Adversary's strongest ∀ moves first and vice versa. On random instances, where good
  moves are hard to find, this is most of the benefit: hints drove 73% of the Prover's
  decisions. On the crafted families, propagation already forces most moves. Hints then
  only add traffic and tie each agent to its partner's line: 0.73 to 1.00× of `pa`.
- **Clause sharing** (crafted: the best single feature; random: modest). A clause records
  where the ∀ side wins and is valid in any search. On the FALSE crafted families
  `pa+clauses` is 1.74× faster than `pa`. In both sets, though, lemmas are adopted far
  more often than they are used (e.g. 4,528 adopted, 288 used, structured).
- **Cube sharing** (crafted TRUE: the best; random: harmful). A cube records "the ∃ side
  wins *given these ∃ moves*", and ∃-reduction removes only the innermost existentials.
  - On random instances the Adversary plays ∃ with the opposite policy and almost never
    reproduces the Prover's moves: 4,877 cubes adopted, 6 uses. It still pays every
    adopted cube's matching cost on every assignment, so 17 instances were lost against
    `solo`.
  - On the crafted families the ∃ moves are largely forced, so both personas make them:
    about 4,000 cubes adopted, 9,083 uses. `pa+cubes` is the fastest configuration on
    the TRUE families (2.23× over `pa`).
- **Together** (`full`), sharing and hints partly cancel. On random instances `full`
  matches `pa+hints` in time but solves two fewer. On crafted instances it is faster than
  `pa+hints` but slower than `pa+clauses`. No configuration is best on both families.

So the design's central claim, "each side's failures are the other's shortcuts", holds,
but only where the two agents' lines overlap. Overlap comes from forced moves on crafted
families, or from hints on random ones.

### Where Linda-space overhead outweighs the gain

- **Easy instances.** The small set is solved in a few rounds, and each confirmation costs
  at least one round (the measured mean latency is exactly 1.0 round in every
  configuration). There `solo` beats every team configuration by 1.4 to 2×, even in
  parallel time.
- **Checking.** `solo-trusted` uses its own lemmas the moment it learns them, which
  breaks the "checked before use" rule. On the small set it is indistinguishable from
  `solo`. On harder instances it is 1.17× (scaling) and 1.07× (structured) faster: the
  one-round wait matters when lemmas are reused immediately. It also solves `eq-9`,
  which `solo` misses. This is the real cost of the constraint.
- **The space itself** takes under 1.5% of wall time, except with hints. Every decision
  publishes a move, and every backtrack withdraws moves with `in`. On the scaling set that
  is 12.5% of all wall time in `pa+hints` and 8.2% in `full` (17% on the instances every
  configuration solved).
- **Unused shared cubes** on random instances are the largest real loss. The overhead
  is not in the space but in each adopting agent's matcher.

### Which instance features predict a feature helping

Median wall-time speedup over the plain portfolio (`pa`), on instances both solve:

| group | n | pa+clauses | pa+cubes | pa+hints | full |
|---|---|---|---|---|---|
| random, TRUE | 8 | 1.03 | 1.18 | 4.19 | 6.61 |
| random, FALSE | 41 | 1.14 | 0.97 | 1.05 | 1.30 |
| random, 1 alternation (∀∃) | 11 | 1.06 | 1.06 | 0.88 | 0.84 |
| random, 2 alternations (∃∀∃) | 9 | 1.14 | 1.14 | 2.08 | 2.10 |
| random, 3 alternations | 10 | 1.04 | 0.51 | 1.02 | 0.89 |
| random, 4 alternations | 11 | 1.08 | 0.97 | 1.93 | 1.59 |
| random, 5 alternations | 8 | 1.42 | 0.51 | 2.97 | 2.37 |
| crafted, FALSE | 21 | 1.74 | 0.95 | 0.81 | 0.92 |
| crafted, TRUE | 8 | 1.08 | 2.23 | 0.85 | 1.51 |

- **Hints help TRUE random instances, deep prefixes, and prefixes starting with ∃.** They
  give 4.2× (hints alone) to 6.6× (`full`) on TRUE random instances, and 2 to 3× at 2, 4
  and 5 alternations. They do
  nothing or hurt on shallow ∀-first prefixes (1 and 3 alternations), which are mostly
  easy FALSE instances.
- **Clause sharing helps FALSE crafted families** (1.74×) and, a little, everything else.
- **Cube sharing helps TRUE crafted families** (2.23×). It hurts random instances with
  more than two alternations (0.51×).
- **Who proves the answer.** With no sharing, each persona proves its own outcome on
  random instances: the Adversary 38 of 41 FALSE answers, the Prover 6 of 8 TRUE answers.
  With hints, the Prover also proves 14 to 16 of the FALSE answers. On the crafted
  families the Prover proves most answers of both kinds in every configuration, because
  its strong-∃ play reaches the refutation of an unwinnable ∃ block quickly.
- **What the solver as a whole cannot do.** The negated crafted families (TRUE,
  Tseitin-encoded) are solved only at small sizes: QPARITY up to n = 4 (every size
  tried), EQ to n = 4, KBKF only t = 2 (t = 3 by the two-searcher configurations). Model
  cubes over Tseitin variables do not generalize, a known weakness of cube learning on
  CNF encodings of negated formulas. The FALSE families are solved much further: KBKF to
  t = 8, EQ to n = 8 (n = 9 with clause sharing), QPARITY to n = 8.

## 5. Where the system fails, and how that was detected

| Failure | How it showed | Seen |
|---|---|---|
| Wrong answer | brute force on ≤ 20 variables; independent proof replay; agreement between configurations | never |
| Invariant broken (a certificate cannot pass a level) | the `climb_stuck` / `root_broken` rules mark the run `failed` | twice during development: a decision taken on a frontier that truth maintenance had not finished deriving (fixed with salience bands; now caught statically by lint `L0504`) |
| Out of memory | `RLIMIT_AS` 4 GB → status `memout` | once (`pa`, `alt3-n250-r1.2-s2`, after 588 s). Cause: the runtime interned every list value ever stored in a fact and never freed any, and the searcher's trail is a list rewritten on every assignment. Fixed: the interner now drops values no live fact refers to. Re-run under the same 4 GB cap, the pair times out at 600 s with a peak RSS of 1.4 GB; its row in `results/scaling.jsonl` is that re-run. |
| Timeout | 600 s | 63 runs on scaling, 45 on structured |
| Stall (no agent can act, no answer) | the scheduler stops with status `stalled` | never |
| Checker rejection | `bad` tuples | none of the 1,099 runs' lemmas; only the forgery injected in the tests |

## 6. Soundness

Every confirmed clause is implied by Φ, and every confirmed cube implies Φ, under Φ's own
prefix.

- **Clauses.** A confirmed clause is derived from matrix clauses by Q-resolution
  (existential pivot, no tautological resolvent) and ∀-reduction (removing a universal
  literal inner to every existential literal of the clause). Both rules preserve
  equivalence when the result is conjoined: Φ ≡ Φ ∧ C. This is the soundness of
  Q-resolution (Kleine Büning, Karpinski and Flögel).
- **Cubes.** A confirmed cube is derived from model cubes: consistent sets of literals that
  meet every matrix clause, so φ is true wherever they hold. The derivation uses consensus
  (universal pivot, no clash) and ∃-reduction. Both rules preserve Φ ≡ Φ ∨ K, the dual
  system's soundness.

Neither property depends on how the lemma was found. It does not depend on the producer's
search state, its persona, or anything it read. So a lemma is equally valid in every other
agent's search: adding C to the clause base or K to the cube base leaves the value of Φ
unchanged, and so does every propagation, conflict or hit that follows from it.

A lemma reaches another agent's base only through an `ok` tuple. The Checker writes `ok`
after replaying the derivation step by step, and only the Checker can write `ok`: the
space refuses that type from anyone else. A forged or corrupted lemma is rejected with
`bad`, and so is anything that cites it (a test injects one; it is never adopted). So no
agent can push another to a wrong answer. Move hints are the one channel that is not
checked, and they cannot cause a wrong answer either: they change which value is tried
first, never what is concluded. The answer itself is the value of an empty lemma that the
Checker confirmed:
- an empty clause implied by Φ means Φ is FALSE;
- an empty cube that implies Φ means Φ is TRUE.

The Coordinator reads the value off the lemma's kind, not off the searcher's claim, and
an independent Python checker replays the whole proof DAG again.

## 7. The design's questions, answered in a line each

- **Does splitting by game role help on QBF?** When the two agents' lines overlap, yes.
  On crafted families with forced moves, sharing lemmas between the Prover and the
  Adversary solves instances the baseline cannot. On random instances the knowledge is
  valid but lands in the wrong part of the tree unless hints align the agents.
- **Is checking worth its cost?** It costs 7 to 17% on hard instances (one scheduling
  round per lemma) and makes forged or buggy knowledge harmless. For a system whose
  agents need not trust each other, that is a good trade.
- **Is the space a bottleneck?** No, except for move-hint traffic.
- **Did the team beat one agent?** On crafted families, yes (`pa+clauses`: two more
  instances, 1.42× in parallel time). On random instances, no (the best team equals the
  baseline's solved count, at 0.74× its parallel speed).

## 8. Reproducing

```sh
python examples/qbf/host/qbf_instances.py                # writes examples/qbf/instances/
examples/qbf/host/run_all.sh                             # every set and configuration; resumable
python examples/qbf/host/qbf_report.py examples/qbf/results/{small,scaling,structured}.jsonl
python -m pytest tests/test_qbf.py
```

The whole benchmark is 26.7 hours of run time, about 9 hours with three runs at a time on
four cores. `results/structured-calibration-solo-120s.jsonl` is the earlier 120 s baseline
run used to choose the structured sizes.

## 9. Per-instance results

"Truth" is brute-force expansion, given for instances with ≤ 20 variables. Times are wall
seconds. A certificate is "checked" when the independent proof checker replayed the final
lemma's whole derivation from the matrix and obtained the reported value. The tables show
the full system and the baseline. Every configuration's runs, with all metrics, are in
`results/*.jsonl`.

### Small set (≤ 20 variables)

| instance | vars | clauses | truth (brute force) | full: result | time s | certificate checked | solo: result | time s | certificate checked |
|---|---|---|---|---|---|---|---|---|---|
| 2qbf-AE-m26-s0 | 16 | 26 | TRUE | TRUE | 0.28 | yes | TRUE | 0.101 | yes |
| 2qbf-AE-m26-s1 | 16 | 26 | TRUE | TRUE | 0.348 | yes | TRUE | 0.11 | yes |
| 2qbf-AE-m26-s2 | 16 | 26 | TRUE | TRUE | 0.434 | yes | TRUE | 0.117 | yes |
| 2qbf-AE-m26-s3 | 16 | 26 | TRUE | TRUE | 0.237 | yes | TRUE | 0.097 | yes |
| 2qbf-AE-m26-s4 | 16 | 26 | TRUE | TRUE | 0.337 | yes | TRUE | 0.157 | yes |
| 2qbf-AE-m30-s0 | 16 | 30 | FALSE | FALSE | 0.331 | yes | FALSE | 0.126 | yes |
| 2qbf-AE-m30-s1 | 16 | 30 | FALSE | FALSE | 0.29 | yes | FALSE | 0.149 | yes |
| 2qbf-AE-m30-s2 | 16 | 30 | TRUE | TRUE | 0.393 | yes | TRUE | 0.155 | yes |
| 2qbf-AE-m30-s3 | 16 | 30 | TRUE | TRUE | 0.37 | yes | TRUE | 0.227 | yes |
| 2qbf-AE-m30-s4 | 16 | 30 | TRUE | TRUE | 0.23 | yes | TRUE | 0.112 | yes |
| 2qbf-AE-m34-s0 | 16 | 34 | TRUE | TRUE | 0.306 | yes | TRUE | 0.133 | yes |
| 2qbf-AE-m34-s1 | 16 | 34 | FALSE | FALSE | 0.359 | yes | FALSE | 0.138 | yes |
| 2qbf-AE-m34-s2 | 16 | 34 | FALSE | FALSE | 0.41 | yes | FALSE | 0.215 | yes |
| 2qbf-AE-m34-s3 | 16 | 34 | TRUE | TRUE | 0.214 | yes | TRUE | 0.152 | yes |
| 2qbf-AE-m34-s4 | 16 | 34 | TRUE | TRUE | 0.229 | yes | TRUE | 0.124 | yes |
| 2qbf-EA-m16-s0 | 16 | 16 | TRUE | TRUE | 0.17 | yes | TRUE | 0.079 | yes |
| 2qbf-EA-m16-s1 | 16 | 16 | TRUE | TRUE | 0.119 | yes | TRUE | 0.068 | yes |
| 2qbf-EA-m16-s2 | 16 | 16 | TRUE | TRUE | 0.162 | yes | TRUE | 0.085 | yes |
| 2qbf-EA-m16-s3 | 16 | 16 | TRUE | TRUE | 0.108 | yes | TRUE | 0.065 | yes |
| 2qbf-EA-m16-s4 | 16 | 16 | TRUE | TRUE | 0.14 | yes | TRUE | 0.08 | yes |
| 2qbf-EA-m20-s0 | 16 | 20 | TRUE | TRUE | 0.134 | yes | TRUE | 0.079 | yes |
| 2qbf-EA-m20-s1 | 16 | 20 | FALSE | FALSE | 0.169 | yes | FALSE | 0.097 | yes |
| 2qbf-EA-m20-s2 | 16 | 20 | TRUE | TRUE | 0.137 | yes | TRUE | 0.083 | yes |
| 2qbf-EA-m20-s3 | 16 | 20 | FALSE | FALSE | 0.143 | yes | FALSE | 0.09 | yes |
| 2qbf-EA-m20-s4 | 16 | 20 | FALSE | FALSE | 0.178 | yes | FALSE | 0.093 | yes |
| 2qbf-EA-m24-s0 | 16 | 24 | TRUE | TRUE | 0.142 | yes | TRUE | 0.089 | yes |
| 2qbf-EA-m24-s1 | 16 | 24 | FALSE | FALSE | 0.158 | yes | FALSE | 0.091 | yes |
| 2qbf-EA-m24-s2 | 16 | 24 | FALSE | FALSE | 0.162 | yes | FALSE | 0.097 | yes |
| 2qbf-EA-m24-s3 | 16 | 24 | TRUE | TRUE | 0.135 | yes | TRUE | 0.09 | yes |
| 2qbf-EA-m24-s4 | 16 | 24 | FALSE | FALSE | 0.16 | yes | FALSE | 0.095 | yes |
| 3qbf-AEA-m16-s0 | 16 | 16 | TRUE | TRUE | 0.137 | yes | TRUE | 0.07 | yes |
| 3qbf-AEA-m16-s1 | 16 | 16 | FALSE | FALSE | 0.167 | yes | FALSE | 0.08 | yes |
| 3qbf-AEA-m16-s2 | 16 | 16 | TRUE | TRUE | 0.327 | yes | TRUE | 0.104 | yes |
| 3qbf-AEA-m16-s3 | 16 | 16 | TRUE | TRUE | 0.151 | yes | TRUE | 0.103 | yes |
| 3qbf-AEA-m16-s4 | 16 | 16 | FALSE | FALSE | 0.203 | yes | FALSE | 0.085 | yes |
| 3qbf-AEA-m20-s0 | 16 | 20 | TRUE | TRUE | 0.137 | yes | TRUE | 0.087 | yes |
| 3qbf-AEA-m20-s1 | 16 | 20 | TRUE | TRUE | 0.221 | yes | TRUE | 0.093 | yes |
| 3qbf-AEA-m20-s2 | 16 | 20 | FALSE | FALSE | 0.153 | yes | FALSE | 0.1 | yes |
| 3qbf-AEA-m20-s3 | 16 | 20 | FALSE | FALSE | 0.237 | yes | FALSE | 0.105 | yes |
| 3qbf-AEA-m20-s4 | 16 | 20 | FALSE | FALSE | 0.22 | yes | FALSE | 0.104 | yes |
| 3qbf-AEA-m24-s0 | 16 | 24 | TRUE | TRUE | 0.21 | yes | TRUE | 0.105 | yes |
| 3qbf-AEA-m24-s1 | 16 | 24 | FALSE | FALSE | 0.209 | yes | FALSE | 0.11 | yes |
| 3qbf-AEA-m24-s2 | 16 | 24 | FALSE | FALSE | 0.236 | yes | FALSE | 0.17 | yes |
| 3qbf-AEA-m24-s3 | 16 | 24 | FALSE | FALSE | 0.231 | yes | FALSE | 0.117 | yes |
| 3qbf-AEA-m24-s4 | 16 | 24 | FALSE | FALSE | 0.208 | yes | FALSE | 0.148 | yes |
| 3qbf-EAE-m40-s0 | 20 | 40 | TRUE | TRUE | 0.426 | yes | TRUE | 0.224 | yes |
| 3qbf-EAE-m40-s1 | 20 | 40 | TRUE | TRUE | 0.336 | yes | TRUE | 0.165 | yes |
| 3qbf-EAE-m40-s2 | 20 | 40 | TRUE | TRUE | 0.453 | yes | TRUE | 0.255 | yes |
| 3qbf-EAE-m40-s3 | 20 | 40 | TRUE | TRUE | 0.256 | yes | TRUE | 0.149 | yes |
| 3qbf-EAE-m40-s4 | 20 | 40 | TRUE | TRUE | 0.249 | yes | TRUE | 0.168 | yes |
| 3qbf-EAE-m45-s0 | 20 | 45 | TRUE | TRUE | 0.431 | yes | TRUE | 0.201 | yes |
| 3qbf-EAE-m45-s1 | 20 | 45 | FALSE | FALSE | 0.81 | yes | FALSE | 0.392 | yes |
| 3qbf-EAE-m45-s2 | 20 | 45 | TRUE | TRUE | 0.435 | yes | TRUE | 0.208 | yes |
| 3qbf-EAE-m45-s3 | 20 | 45 | TRUE | TRUE | 0.873 | yes | TRUE | 0.4 | yes |
| 3qbf-EAE-m45-s4 | 20 | 45 | TRUE | TRUE | 0.47 | yes | TRUE | 0.237 | yes |
| 3qbf-EAE-m50-s0 | 20 | 50 | FALSE | FALSE | 0.693 | yes | FALSE | 0.296 | yes |
| 3qbf-EAE-m50-s1 | 20 | 50 | TRUE | TRUE | 0.311 | yes | TRUE | 0.169 | yes |
| 3qbf-EAE-m50-s2 | 20 | 50 | TRUE | TRUE | 0.344 | yes | TRUE | 0.173 | yes |
| 3qbf-EAE-m50-s3 | 20 | 50 | TRUE | TRUE | 0.308 | yes | TRUE | 0.192 | yes |
| 3qbf-EAE-m50-s4 | 20 | 50 | FALSE | FALSE | 1.235 | yes | FALSE | 0.585 | yes |
| sanity-AE-true | 2 | 2 | TRUE | TRUE | 0.065 | yes | TRUE | 0.037 | yes |
| sanity-EA-false | 2 | 2 | FALSE | FALSE | 0.046 | yes | FALSE | 0.03 | yes |

### Scaling set

| instance | vars | clauses | truth (brute force) | full: result | time s | certificate checked | solo: result | time s | certificate checked |
|---|---|---|---|---|---|---|---|---|---|
| alt1-n150-r1.2-s0 | 150 | 180 | - | FALSE | 8.799 | yes | FALSE | 3.325 | yes |
| alt1-n150-r1.2-s1 | 150 | 180 | - | timeout | 602.036 | no | timeout | 600.485 | no |
| alt1-n150-r1.2-s2 | 150 | 180 | - | FALSE | 3.008 | yes | FALSE | 1.174 | yes |
| alt1-n150-r1.4-s0 | 150 | 210 | - | FALSE | 5.771 | yes | FALSE | 2.284 | yes |
| alt1-n150-r1.4-s1 | 150 | 210 | - | FALSE | 2.292 | yes | FALSE | 1.225 | yes |
| alt1-n150-r1.4-s2 | 150 | 210 | - | FALSE | 3.219 | yes | FALSE | 1.342 | yes |
| alt1-n250-r1.2-s0 | 250 | 300 | - | FALSE | 5.87 | yes | FALSE | 2.464 | yes |
| alt1-n250-r1.2-s1 | 250 | 300 | - | FALSE | 5.657 | yes | FALSE | 2.43 | yes |
| alt1-n250-r1.2-s2 | 250 | 300 | - | FALSE | 7.691 | yes | FALSE | 2.471 | yes |
| alt1-n250-r1.4-s0 | 250 | 350 | - | FALSE | 5.964 | yes | FALSE | 2.367 | yes |
| alt1-n250-r1.4-s1 | 250 | 350 | - | FALSE | 46.594 | yes | FALSE | 6.893 | yes |
| alt1-n250-r1.4-s2 | 250 | 350 | - | FALSE | 5.592 | yes | FALSE | 2.383 | yes |
| alt2-n120-r1.6-s0 | 120 | 192 | - | timeout | 604.595 | no | FALSE | 361.447 | yes |
| alt2-n120-r1.6-s1 | 120 | 192 | - | TRUE | 7.465 | yes | TRUE | 2.702 | yes |
| alt2-n120-r1.6-s2 | 120 | 192 | - | TRUE | 292.796 | yes | TRUE | 277.166 | yes |
| alt2-n120-r2.0-s0 | 120 | 240 | - | FALSE | 41.869 | yes | FALSE | 66.522 | yes |
| alt2-n120-r2.0-s1 | 120 | 240 | - | FALSE | 74.412 | yes | FALSE | 110.711 | yes |
| alt2-n120-r2.0-s2 | 120 | 240 | - | FALSE | 179.492 | yes | timeout | 603.655 | no |
| alt2-n80-r1.6-s0 | 80 | 128 | - | TRUE | 5.247 | yes | TRUE | 3.137 | yes |
| alt2-n80-r1.6-s1 | 80 | 128 | - | TRUE | 6.211 | yes | TRUE | 3.213 | yes |
| alt2-n80-r1.6-s2 | 80 | 128 | - | TRUE | 5.241 | yes | TRUE | 2.744 | yes |
| alt2-n80-r2.0-s0 | 80 | 160 | - | FALSE | 35.521 | yes | FALSE | 9.705 | yes |
| alt2-n80-r2.0-s1 | 80 | 160 | - | FALSE | 21.957 | yes | FALSE | 10.453 | yes |
| alt2-n80-r2.0-s2 | 80 | 160 | - | TRUE | 15.733 | yes | TRUE | 7.554 | yes |
| alt3-n150-r1.2-s0 | 150 | 180 | - | FALSE | 46.74 | yes | FALSE | 19.537 | yes |
| alt3-n150-r1.2-s1 | 150 | 180 | - | FALSE | 18.351 | yes | FALSE | 21.963 | yes |
| alt3-n150-r1.2-s2 | 150 | 180 | - | FALSE | 22.328 | yes | FALSE | 11.172 | yes |
| alt3-n150-r1.4-s0 | 150 | 210 | - | FALSE | 24.762 | yes | FALSE | 16.302 | yes |
| alt3-n150-r1.4-s1 | 150 | 210 | - | FALSE | 29.629 | yes | FALSE | 11.916 | yes |
| alt3-n150-r1.4-s2 | 150 | 210 | - | FALSE | 20.532 | yes | FALSE | 8.587 | yes |
| alt3-n250-r1.2-s0 | 250 | 300 | - | FALSE | 91.161 | yes | FALSE | 92.592 | yes |
| alt3-n250-r1.2-s1 | 250 | 300 | - | timeout | 603.6 | no | FALSE | 65.816 | yes |
| alt3-n250-r1.2-s2 | 250 | 300 | - | timeout | 600.8 | no | timeout | 602.473 | no |
| alt3-n250-r1.4-s0 | 250 | 350 | - | FALSE | 102.378 | yes | FALSE | 50.098 | yes |
| alt3-n250-r1.4-s1 | 250 | 350 | - | FALSE | 172.152 | yes | FALSE | 56.608 | yes |
| alt3-n250-r1.4-s2 | 250 | 350 | - | FALSE | 382.573 | yes | FALSE | 399.759 | yes |
| alt4-n120-r1.6-s0 | 120 | 192 | - | FALSE | 139.275 | yes | FALSE | 223.396 | yes |
| alt4-n120-r1.6-s1 | 120 | 192 | - | TRUE | 5.816 | yes | TRUE | 2.402 | yes |
| alt4-n120-r1.6-s2 | 120 | 192 | - | FALSE | 7.521 | yes | FALSE | 4.025 | yes |
| alt4-n120-r2.0-s0 | 120 | 240 | - | FALSE | 31.923 | yes | FALSE | 28.748 | yes |
| alt4-n120-r2.0-s1 | 120 | 240 | - | FALSE | 7.437 | yes | FALSE | 5.646 | yes |
| alt4-n120-r2.0-s2 | 120 | 240 | - | FALSE | 6.802 | yes | FALSE | 3.766 | yes |
| alt4-n80-r1.6-s0 | 80 | 128 | - | FALSE | 27.531 | yes | FALSE | 8.844 | yes |
| alt4-n80-r1.6-s1 | 80 | 128 | - | TRUE | 2.75 | yes | TRUE | 1.317 | yes |
| alt4-n80-r1.6-s2 | 80 | 128 | - | FALSE | 15.854 | yes | FALSE | 6.421 | yes |
| alt4-n80-r2.0-s0 | 80 | 160 | - | FALSE | 23.789 | yes | FALSE | 13.838 | yes |
| alt4-n80-r2.0-s1 | 80 | 160 | - | FALSE | 15.776 | yes | FALSE | 8.692 | yes |
| alt4-n80-r2.0-s2 | 80 | 160 | - | FALSE | 17.488 | yes | FALSE | 7.776 | yes |
| alt5-n150-r1.2-s0 | 150 | 180 | - | TRUE | 32.738 | yes | TRUE | 10.134 | yes |
| alt5-n150-r1.2-s1 | 150 | 180 | - | TRUE | 19.27 | yes | TRUE | 6.452 | yes |
| alt5-n150-r1.2-s2 | 150 | 180 | - | FALSE | 29.979 | yes | FALSE | 13.545 | yes |
| alt5-n150-r1.4-s0 | 150 | 210 | - | FALSE | 55.63 | yes | FALSE | 21.269 | yes |
| alt5-n150-r1.4-s1 | 150 | 210 | - | timeout | 600.559 | no | FALSE | 131.501 | yes |
| alt5-n150-r1.4-s2 | 150 | 210 | - | FALSE | 22.512 | yes | FALSE | 12.103 | yes |
| alt5-n250-r1.2-s0 | 250 | 300 | - | FALSE | 146.683 | yes | FALSE | 107.627 | yes |
| alt5-n250-r1.2-s1 | 250 | 300 | - | timeout | 600.835 | no | timeout | 601.923 | no |
| alt5-n250-r1.2-s2 | 250 | 300 | - | FALSE | 445.57 | yes | FALSE | 51.06 | yes |
| alt5-n250-r1.4-s0 | 250 | 350 | - | FALSE | 53.482 | yes | FALSE | 33.896 | yes |
| alt5-n250-r1.4-s1 | 250 | 350 | - | timeout | 603.34 | no | timeout | 604.165 | no |
| alt5-n250-r1.4-s2 | 250 | 350 | - | FALSE | 237.575 | yes | FALSE | 53.688 | yes |

### Structured set

| instance | vars | clauses | truth (brute force) | full: result | time s | certificate checked | solo: result | time s | certificate checked |
|---|---|---|---|---|---|---|---|---|---|
| eq-10 | 30 | 21 | - | timeout | 604.029 | no | timeout | 602.314 | no |
| eq-2-neg | 11 | 20 | TRUE | TRUE | 0.524 | yes | TRUE | 0.335 | yes |
| eq-2 | 6 | 5 | FALSE | FALSE | 0.255 | yes | FALSE | 0.108 | yes |
| eq-3-neg | 16 | 29 | TRUE | TRUE | 4.319 | yes | TRUE | 3.334 | yes |
| eq-3 | 9 | 7 | FALSE | FALSE | 0.436 | yes | FALSE | 0.21 | yes |
| eq-4-neg | 21 | 38 | - | TRUE | 122.552 | yes | TRUE | 141.429 | yes |
| eq-4 | 12 | 9 | FALSE | FALSE | 0.944 | yes | FALSE | 0.403 | yes |
| eq-5-neg | 26 | 47 | - | timeout | 604.14 | no | timeout | 601.447 | no |
| eq-5 | 15 | 11 | FALSE | FALSE | 2.115 | yes | FALSE | 0.818 | yes |
| eq-6 | 18 | 13 | FALSE | FALSE | 4.106 | yes | FALSE | 2.046 | yes |
| eq-7 | 21 | 15 | - | FALSE | 16.101 | yes | FALSE | 8.582 | yes |
| eq-8 | 24 | 17 | - | FALSE | 64.829 | yes | FALSE | 48.339 | yes |
| eq-9 | 27 | 19 | - | timeout | 601.63 | no | timeout | 603.189 | no |
| kbkf-2-neg | 19 | 39 | TRUE | TRUE | 3.792 | yes | TRUE | 2.888 | yes |
| kbkf-2 | 9 | 10 | FALSE | FALSE | 0.361 | yes | FALSE | 0.129 | yes |
| kbkf-3-neg | 27 | 57 | - | timeout | 601.834 | no | timeout | 602.83 | no |
| kbkf-3 | 13 | 14 | FALSE | FALSE | 0.509 | yes | FALSE | 0.243 | yes |
| kbkf-4-neg | 35 | 75 | - | timeout | 601.119 | no | timeout | 601.583 | no |
| kbkf-4 | 17 | 18 | FALSE | FALSE | 0.997 | yes | FALSE | 0.513 | yes |
| kbkf-5 | 21 | 22 | - | FALSE | 2.317 | yes | FALSE | 1.257 | yes |
| kbkf-6 | 25 | 26 | - | FALSE | 5.964 | yes | FALSE | 3.808 | yes |
| kbkf-7 | 29 | 30 | - | FALSE | 24.266 | yes | FALSE | 15.23 | yes |
| kbkf-8 | 33 | 34 | - | FALSE | 119.906 | yes | FALSE | 95.03 | yes |
| kbkf-9 | 37 | 38 | - | timeout | 600.223 | no | timeout | 602.842 | no |
| qparity-2-neg | 13 | 29 | TRUE | TRUE | 0.559 | yes | TRUE | 0.39 | yes |
| qparity-2 | 5 | 8 | FALSE | FALSE | 0.179 | yes | FALSE | 0.09 | yes |
| qparity-3-neg | 19 | 45 | TRUE | TRUE | 2.451 | yes | TRUE | 2.937 | yes |
| qparity-3 | 7 | 12 | FALSE | FALSE | 0.383 | yes | FALSE | 0.176 | yes |
| qparity-4-neg | 25 | 61 | - | TRUE | 66.927 | yes | TRUE | 195.402 | yes |
| qparity-4 | 9 | 16 | FALSE | FALSE | 0.855 | yes | FALSE | 0.382 | yes |
| qparity-5 | 11 | 20 | FALSE | FALSE | 1.954 | yes | FALSE | 0.912 | yes |
| qparity-6 | 13 | 24 | FALSE | FALSE | 7.021 | yes | FALSE | 3.093 | yes |
| qparity-7 | 15 | 28 | FALSE | FALSE | 18.975 | yes | FALSE | 17.635 | yes |
| qparity-8 | 17 | 32 | FALSE | FALSE | 141.628 | yes | FALSE | 225.228 | yes |
| qparity-9 | 19 | 36 | FALSE | timeout | 601.079 | no | timeout | 603.023 | no |
