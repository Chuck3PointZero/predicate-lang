# SHOP3 in `.pred`

A `.pred` reimplementation of the core of **SHOP3** (`github.com/shop-planner/shop3`, Common
Lisp). Every result below was checked against **a real run of SHOP3** (stored in `oracle/`), not
against a description of it. This file says what is covered and what is not.

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m predicate check examples/shop3
python -m predicate test  examples/shop3          # 16 in-language tests
python -m pytest tests/test_shop3_port.py         # stage 1: 11 checks (see below)
python -m pytest tests/test_shop3_stage2.py       # stage 2: 35 cases x {:first, :all} = 70 comparisons with SHOP3
python -m pytest tests/test_shop3_blocks.py       # blocks world: 17 problems against SHOP3 (SHOP3_FULL=1 adds its 100-block problem, ~80 s)
python -m pytest tests/test_shop3_logistics.py    # logistics: 10 problems against SHOP3 (SHOP3_FULL=1 adds SHOP3's own 15-package problems, ~3.5 min)
```

## Version and status, stated exactly

- **Target:** SHOP3 `master` at commit `ce53f9b51acde8c44dc21eddb1a1c5b97f10536`
  (`shop-version.lisp-expr` = `4.3.1`), run in SBCL 2.2.9.debian on 2026-11-01. SHOP3's own
  README documents "Version 4.2 Release (31 March 2026)" and does not mention 4.3.
- **Ported, and compared with SHOP3's output case by case:** methods (if-then-else branches,
  several methods per task), operators (preconditions taking the first satisfier, add and delete
  lists, costs), axioms with first-true-branch, **ordered and unordered task lists, nested**,
  **`:immediate`**, SHOP3's **forced-immediate reductions**, empty task lists (the internal no-op),
  **protections** (atoms and negated atoms, counted), `:which :first` / `:all` with
  **`:plan-num-limit`**, `:sort-by` (ascending, descending, computed key), `or` / `not` / `forall`
  in preconditions, backtracking with SHOP3's state-list order.
- For each case the comparison is: **the plans, in SHOP3's order, their costs, and the number
  of expansions SHOP3 reports.**
- **Blocks world** (`blocks-normal`, SHOP3's own `block2.lisp`), with goal lists as nested terms:
  17 generated problems (3 to 30 blocks) and SHOP3's `bw_ran_100_1` give **the same plan, cost and
  expansion count as SHOP3** (the 100-block problem: 326 steps, 1,448 expansions, 83 s here).
- **Logistics** (SHOP3's own `logistic.lisp`, with protections and `:immediate` tasks): 10 generated
  problems (2 to 8 cities) **and all thirty-eight of SHOP3's own problems that were run (all ten each at 15,
  20 and 25 packages, and 9 of the ten at 30)** give the same plan, cost and expansion count as SHOP3
  (342 to 2,412 expansions, up to 3,868 backtracks, 14 to 535 s each here).
- **Not ported:** see "Not ported / unverified". Notably `:optimize-cost` and the other `:which` modes.

## The oracle

`oracle/run_cases.lisp` and `oracle/run_shop3.lisp` load SHOP3 in SBCL and print, for each case,
the plans, the cost, and SHOP3's own `Totals` row (plans, costs, expansions, inferences).
`oracle/cases-4.3.1.txt` and `oracle/shop3-4.3.1-sbcl-2.2.9.txt` are that output.
`oracle/cases.lisp` holds the test domains written for this port (SHOP3 syntax; they contain no SHOP3 code);
the cases named `p1`-`p3`, `test-immediate*`, `force-immediate`, `sort-*` load SHOP3's own
example files from the clone. `host/cases.py` lists the same problems for the port.

To regenerate: clone `shop-planner/shop3` to `/home/user/shop-planner/shop3`, clone its
dependencies (`rpgoldman/pddl-tools`, `Shinmera/random-state`, `rpgoldman/fiveam-asdf`,
`didierverna/asdf-flv`, `Shinmera/documentation-utils`, `Shinmera/trivial-indent`) under
`/home/user/lisp`, `apt-get install sbcl cl-alexandria cl-iterate cl-fiveam cl-trivial-garbage`,
then `sbcl --noinform --non-interactive --load oracle/run_cases.lisp 2>/dev/null > oracle/cases-4.3.1.txt`.

Stage 1 is also checked against `examples/toy/basic-example.txt` (a SHOP2 1.0 transcript in the
SHOP3 repo: cost 2.0, 4 expansions) and SHOP3's `tests/sort-by-tests.lisp`,
`tests/plan-num-limit-tests.lisp`, `examples/axiom-else-bug.lisp`, `tests/misc.lisp`; the real run
gives the same results.

## What running SHOP3 showed (things a reading of the sources missed)

Each of these changed the port, and each is covered by a case that fails without it.

1. **Every method reduction is forced to contain an `:immediate` task.** An ordered list gets its
   first task marked, an unordered list is split into one *alternative reduction per top task*,
   each with that task `:immediate`, tried in list order (`task-reductions.lisp`,
   `force-immediate-reduction`). That is why `nested-1` returns 18 plans, 2 of them equal.
2. **Binding order is not SHOP 1.6's.** Each predicate's atoms are a list with the newest first;
   *all* satisfiers of a precondition come out oldest first (the reverse of the depth-first
   search), while `:first` and operator preconditions take the depth-first first match, which is
   the **newest**. Cases `order-1`, `order-2` (45 plans).
3. **Added atoms go on the end; an undo pushes a deleted atom back on the front**, so a backtrack
   can reorder a predicate's atoms. A task's bindings are worked out once, when the search
   reaches it, so undoing later steps does not reorder what is left. Hence the port freezes each
   task's moves (`Move`, `Visited`).
4. **Adds are applied in the reverse of the order written** (`add-1`: `(f 1) (f 2) (f 3)` binds
   3 before 1).
5. **`or` returns the later disjunct first and keeps the later copy of a duplicate** (`logic-or`).
6. **An empty task list becomes `(:ordered (:task !!inop))`** with cost 0; it counts as an
   expansion and is dropped from the plan (`empties-*`).
7. **SHOP3 finds a task by its text, not its place.** It keeps a list of top tasks, removes the *first
   equal* entry when a task is applied or reduced, and acts on the *first equal* task in the network in
   tree order. With two equal tasks in different branches (several packages for one truck and one
   destination) it can complete the first branch's task even though the second was chosen, and release
   that branch's successors. The port first tracked nodes and matched 4 of SHOP3's 10 fifteen-package
   logistics problems; the rest diverged late (problem 1: `!unload-truck package13` where SHOP3 has
   `package11`). The minimal reproduction is `dup2-1`; modelling the list explicitly (`Ent`, `Host`)
   fixed all of them. A task whose text finds nothing in the network is still applied, and the
   plan ends when the list is empty, not when the network is: both as SHOP3 does.
8. A fetch-tool summary of `ordering-example` was wrong (it gave 2 plans for `p1`; SHOP3 gives 3),
   and `axiom-else-bug`'s `testing-check-constraint` raises a `TYPE-ERROR` in 4.3.1.

## How it works

The engine's parts:

| | |
|---|---|
| task network | `Task` nodes are tasks or `ordered` / `unordered` groups; a reduced task becomes its method's group (`Reduced`). `Open`, `Fin`, `Ready` are derived, so truth maintenance keeps the list of top tasks right after every undo. |
| SHOP's top-task list | `Ent` entries, one per task released, in release order (`rank0` = release step, then position in the network); applying or reducing removes the first equal entry and acts on the first equal network node (`Host`) |
| `:immediate` | `Head` is the first immediate entry if any, else every entry |
| domain rules | derive an `Option` (a method branch under a binding, or an operator under a binding) from a `Head`; generic rules turn Options into `Applicable` moves (`:first` keeps the best binding; a method gets one move per top-task alternative) |
| search | one `ChoicePoint` per step; `visit` freezes a task's moves as `Move`s; `commit_method` / `commit_op` take the lowest-ranked untried one; `dead_end` unwinds |
| state | `Holds` atoms stamped `added` / `deleted`, `seq` = place in SHOP3's list, `dk` orders deletions for the undo |
| protections | `Prot` records (one per add), retired by a delete; checked after every operator's effects (`prot_violated_*`) |
| plan output | `Solution` per plan found, with cost; internal `!!` operators left out |

## Layout

| File | |
|---|---|
| `rules/vocab.pred` | templates, task-list builders (`seq_subs`, `par_subs`, `mark_imm`) |
| `rules/sense.pred` | `PlanRequest` to plan, root, agenda, initial atoms |
| `rules/derive.pred` | network (release, completion, ready), heads, options to moves, the no-op |
| `rules/procedure.pred` | the loop, effects, protections, dead ends, unwinding |
| `rules/guard.pred`, `decide.pred` | depth bound and backtrack budget, `Advice` |
| `domains/*.pred` | one file per domain, each original quoted as a comment |
| `domains/shop3.test.pred` | the in-language tests |
| `host/shop3_host.py`, `host/cases.py` | run a request, read the plans; the case table and oracle parser |
| `oracle/` | the driver, the cases in SHOP3 syntax, SHOP3's output |

## Not ported / unverified

- **Blocks world `plan200` / `plan300`** (200 and 300 blocks): not run. The 100-block problem took 83 s and
  the cost grows with the size, so these were not attempted. The domain itself is ported (see above).
- **UM-Translog**: not attempted.
- **Logistics problems of 30 to 60 packages** (`Log_ran_problems_30` to `_60`): SHOP3's plans for all of them are in `oracle/logistics-4.3.1.txt`. The port was run on the 20- and 25-package problems (all 20 match) and on 9 of the ten 30-package problems (all 9 match; 1,603 to 2,412 expansions, 260 to 535 s each): 29 of 29 in `oracle/logistics-port-results.txt`. The last 30-package problem and sizes 35 to 60 were not finished, so there is no claim for them. A first run of `log-ran-35-1` stopped unfinished at the project's 2,000,000-firing budget (about 600 s); `host/run_logistics_sizes.py` now asks for far more and labels such a run UNFINISHED.
- **`:optimize-cost`** (branch and bound), `:shallowest`, `:all-shallowest`, `:id-all`, `:random`,
  `find-plans-stack`: not attempted. No claim is made.
- **`assign`, `assign*`, `eval`, `call`, `setof`, `bagof`, `enforce`, `imply`**: `check`
  expressions cover pure `eval`/`call`. `unbound-example` (atoms with two numeric arguments,
  `assign`) is in the oracle (`unbound-1`: `(!a1 3 7 8 10)`) but not ported: an atom here has
  symbolic arguments plus at most one number.
- **`and` with a `forall` conjunct**: SHOP3 returns the satisfiers in a different order
  (`logic-forall-pick`: 4 before 5 although 5 was added first). The rule has not been worked out.
  This is an observed mismatch with the port's order, not a verified behaviour.
- **`sort-example` `p4`** (symbolic comparator via `assign`): SHOP3 4.3.1 itself signals an error
  (`The variable PREFERRED is unbound`); `p5` works and is ported.
- **Protections** other than an atom or a negated atom (SHOP3 accepts any logical expression).
- `:immediate` tasks given directly in a problem's task list, plan trees, plan repair, MCTS,
  PDDL (including 4.2's `:derived-predicates`), HDDL, command-line applications.
- The same results were not produced on another Lisp, or by SHOP3's own FiveAM suite (not run).
- Performance: 0.6 to 2 s and 2,600 to 5,300 firings for the 18 to 45 plan cases (`:all`); large problems were not tried.

## Language gaps hit

| Gap | Minimal reproduction here |
|---|---|
| structured terms | closed by spec §8.5 "Nested terms": blocks world needed `(?g . ?rest)`, a variable as an add list, and goal lists as arguments. Still missing: destructuring in `when` patterns (the port uses `let b = match(…)`), and `setof` (verify-solution checks "every goal holds" with a `not`/`not` instead) |
| `let` is lazy | a `let` whose value is never used does not stop a rule from firing when it is undefined: `let b = match(…)` needs `check defined(b)` (found when `need-to-move` fired for every block) |
| an atom is symbols plus one number | `(foo 3 7)` (two numbers), `(quality 1 preferred)` (number then symbol) must be re-encoded |
| sort keys must be numbers | `sort-example`'s `test-compare` is a Lisp function; the port writes its key out by hand |
| a template cannot be chosen from data | each domain is its own rules testing `Head(domain: …, name: …)` |
| a rule cannot build a nested task list | the author writes `subs` tuples with paths and `top` flags (`seq_subs`, `par_subs` cover flat lists) |
| string interpolation cannot contain a string literal | `"{join(path, ".")}"` is a parse error (`P0105`); worked around with a `fn` |
| `let` is allowed in `when`, not in `then` | `P0103` |

No compiler, runtime or spec change was made.

## Provenance

SHOP3 is licensed **MPL 1.1 / GPL 2.0 / LGPL 2.1** (the `shop3.lisp` header says "MPL/GPL/LGPL
triple license"; its README names only MPL). This port is an independent reimplementation; see
[`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md).

Nothing is copied from SHOP3's Lisp. The port was written after reading, from a SHOP3 clone
(commit `ce53f9b`): `README.md`, `shop3/shop-version.lisp-expr`, `docs/ChangeLog.md`,
`docs/legacy-SHOP2-README.txt`, `shop2-maryland-changelog.txt`, the manual's first 100,000
characters, `shop3.lisp`, `planning-engine/search.lisp`, `planning-engine/task-reductions.lisp`
(release, immediate forcing, operators), `planning-engine/protections.lisp`,
`common/tagged-state.lisp` and `common/state-utils.lisp` (state lists), and the example and test
files named above. The port is written from the behaviour those showed and from the run results;
the comments quote one-line SHOP3-syntax forms of the domains. The engine descends from
an earlier SHOP 1.6.2 port (not included in this repository).
