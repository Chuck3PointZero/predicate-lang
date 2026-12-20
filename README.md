# Predicate

An agent-first rule language. An agent's instructions are written as rules in code
(`.pred`), compiled to Python, and run on a Rete-based rule engine. Where a decision
genuinely needs a model, the rules ask the **judgment layer**, a System One service that
answers typed questions with calibrated confidence, or abstains. Teams of agents
coordinate through **Linda**, a tuple-space service written in the language.

## Why Predicate for agents

Most of the instructions an agent is given are already shaped like a rule: *when* these
conditions hold, *then* do or forbid this. For example: "never edit `generated/`", "a
schema change must bump the version", "when a test fails, rerun it alone first".

Predicate writes those instructions as rules in code, instead of leaving them as prose
that an agent has to hold in memory or in a prompt and interpret each time:

- **The same facts give the same decisions.** Rules run on a rule engine, not a model,
  so behaviour does not drift between runs.
- **Instructions can be tested.** Tests are part of the language, and every example in
  this repository is part of its test suite.
- **Facts are typed.** Every fact has a declared shape, and the checker rejects a rule
  that misspells a slot or compares an `int` with a `str`.
- **Derived facts stay honest.** Truth maintenance is the default: a fact a rule derived
  disappears by itself when the reasons for it go away.
- **Decisions can be read and traced.** Each rule can cite the instruction it enforces,
  and the host reads the decisions (`Deny`, `Warn`, `RequireReview`, …) the rules assert.

## The judgment layer (System One)

Some instructions genuinely need judgment: "the body explains why", "this test's
expectation is wrong". Predicate keeps these separate from the rules. A program declares
a **judgment**, a typed question answered by a model outside the engine, and a rule
requests it with `ask`. The model handles the uncertain part; everything else stays rules
that you can read and test.

What the judgment layer does for an agent:

- **Typed questions in, probabilities out.** The judgment service puts the question to
  the model over a System One interface and receives a probability for each answer.
- **Confidence is computed, not claimed.** The service computes the confidence itself
  from the model's probabilities, rather than from what the model says about itself.
- **Answers are gated by calibration.** The answer arrives as a fact, and `judged`
  matches it only when the confidence meets the threshold in the judgment's calibration
  file. Rules never compare against a literal threshold, and rule source contains no
  probabilities.
- **Asking never blocks.** Rules never wait on a model call. The host reads decisions
  when the deterministic cycle reaches quiescence, and an answer that arrives later fires
  its rules in a later cycle.
- **Not sure is an answer the program handles.** When the service cannot answer, times
  out, or gets a malformed result, it abstains. Each judgment declares what abstaining
  means (`ignore`, `note`, `advise` or `escalate`), and a judgment must have a rule that
  handles `abstained` unless its policy is `ignore`.
- **A model can never be the only thing behind a `Deny`.** The checker rejects a rule
  that acts on a judgment and asserts `Deny` or retracts a decision. Judgments may lead
  to `Warn`, `Note`, `Advice`, `Escalate`, or a `ReviewRequest`.
- **Tests stay deterministic.** Tests and replay use recorded judgment facts.

### The three response types

| Type | Question | Example |
|---|---|---|
| `yesno` | Is this true or not? | "Does the commit body explain why the change was made, not only what changed?" |
| `choice[a, b, c]` | Which one of a fixed set of options? | With `permute n`, the question is asked under `n` orders of the options, and the service abstains if the likeliest option differs between orders. |
| `score[1..5]` | Where does this fall on an ordered scale? | Rate something against an ordinal rubric. |

In the [`schank`](examples/schank/) example, rules notice that a step is missing from a
story ("John ordered a steak. He left."). A `yesno` judgment then asks whether the step
was done but not mentioned, and its answer can only add `Advice`; it never retracts the
recorded deviation.

See the [language specification, §10](docs/pred-language-spec.md) and the
[judgment worker](docs/judgment-worker.md).

## Components

| Component | Where | Documentation |
|---|---|---|
| **The `.pred` language** | | [`docs/pred-language-spec.md`](docs/pred-language-spec.md), the specification; [`docs/tutorial/`](docs/tutorial/), a three-part tutorial (the language, the travelling salesman, QBF with cooperating agents) and a standalone tutorial on [job-shop scheduling with machine agents](docs/tutorial/4-jobshop.md) |
| **Compiler and runtime** | [`predicate/`](predicate/) | [`docs/compiler.md`](docs/compiler.md): how programs become engine rules, deviations from the spec, what the examples taught |
| **Install** | | [`docs/install.md`](docs/install.md): everything needed to run a `.pred` program (Python 3.12, the locked dependencies, the CLI, optionally Linda and a judgment backend); [`docs/judgment-worker.md`](docs/judgment-worker.md): the worker that answers `ask` |
| **Linda service** | [`linda/`](linda/) | [`docs/linda.md`](docs/linda.md): a Linda tuple space whose space is a `.pred` program, served over REST and WebSocket, with named spaces, API keys, leased subscriptions and single-writer tuple types |

### Install as a package

```sh
python -m build                                                    # builds dist/predicate_lang-1.0.0-*.whl
python3.12 -m pip install "dist/predicate_lang-1.0.0-py3-none-any.whl[linda]"
# once published to PyPI: python3.12 -m pip install "predicate-lang[linda]"
predicate test  my_project
linda serve --port 8765
```

The distribution is named `predicate-lang` (the name `predicate` on PyPI belongs to an
unrelated project); the import names are `predicate` and `linda`. The `linda` extra adds
the service's HTTP dependency. Tested on CPython 3.12, Linux x86_64.

### From a source checkout

```sh
python -m pip install --require-hashes -r requirements-dev.txt
python -m predicate test examples/astar
python -m predicate run  examples/astar --facts examples/astar/data/maze.facts
python -m linda serve --port 8765                   # the Linda service
python -m pytest tests
```

## Job-shop scheduling with machine agents

**Tutorial: [docs/tutorial/4-jobshop.md](docs/tutorial/4-jobshop.md)**

A job shop scheduled by `.pred` agents, one per machine. They coordinate only through a
Linda space, and each agent owns its machine's sequence; a coordinator paces the phases
but never sequences anything itself.
- **Lower bounds in parallel.** Every machine publishes its preemptive one-machine
  bound. Any phase stops at once when a schedule reaches the bound, because that
  schedule is optimal.
- **A distributed Shifting Bottleneck.** Unsequenced machines solve their one-machine
  problems in parallel, the bottleneck commits its sequence, and earlier machines
  re-optimize.
- **A token race.** Machines find improving critical swaps, and a move is committed only
  by whoever takes the token with `inp`: an optimistic lock.
- **A sealed-bid auction.** For tabu search, every machine bids its best allowed move
  from its own tabu list, and the coordinator awards one per iteration. This is how the
  search accepts worsening moves and escapes local optima.

```sh
python examples/jobshop/host/jobshop_run.py ft06 --config team
```

What the benchmark found (13 instances from 6×6 to 10×10, five configurations, every
schedule checked independently):
- **The full team finds the optimum on 10 of the 12 instances where it is known**,
  ft06 included (55). The other two are 0.7% and 3.1% above it.
- **The agents can prove optimality.** A schedule equal to their own lower bound stops
  the run, and that happened on two instances the exact branch and bound couldn't
  prove in 120 s. On a 10×10 instance with no known optimum, the team finds 820, within
  5.4% of its bound; the branch and bound's best in 120 s is 906.
- **Each phase earns its place.** Shifting Bottleneck alone is optimal on 3 of the 12.
  The race helps only where an improving move exists. The auction closes most of the
  remaining gap.
- **Parallelism grows with the shop.** In simulated parallel time, six machine agents are
  about 2× faster than one agent owning every machine, and ten are 2.9× faster. The
  coordinator's one-at-a-time phases limit the gain.
- **A race costs reproducibility.** When two machines race for the token, the winner
  depends on arrival order. On one instance that led to a different, slightly worse
  schedule. Construction and the auction never depend on who owns which machine.

[Example](examples/jobshop/) · [tutorial](docs/tutorial/4-jobshop.md) ·
[results](examples/jobshop/README.md#results)

## QBF with cooperating agents

The largest program in the repository decides quantified Boolean formulas (QDIMACS) with
a team of `.pred` agents that coordinate only through a Linda space:
- a **Prover** and an **Adversary** run a game-tree search with clause and cube learning,
  each playing its own side of the game well;
- a **Checker** replays every learned lemma before anyone may use it;
- a **Coordinator** turns a checked proof into the answer.

Every answer carries a certificate (a Q-resolution refutation, or a cube-resolution
proof) that an independent checker replays.

```sh
python examples/qbf/host/qbf_run.py examples/qbf/instances/small/sanity-EA-false.qdimacs --config full --brute
```

What the benchmark found (1,099 runs: three instance sets, seven configurations, 600 s
each):
- **No wrong answer.** Every answer is certified, every answer on ≤ 20 variables matches
  brute force, and no two configurations disagree.
- **On crafted families, cooperation solves new instances.** Sharing learned clauses
  solves two that a single agent cannot, and is 1.42× faster in simulated parallel time.
- **On random instances, it only catches up.** Move hints lift the two-agent portfolio
  from 49 to 55 solved, the single agent's count, but no team configuration beats it.
- **Which feature helps depends on whether the agents' lines overlap.** Shared cubes are
  heavily used on crafted families, where moves are forced, and almost never on random
  ones. Checking every lemma first costs 7 to 17% on hard instances.

[Design](examples/qbf/DESIGN.md) · [report](examples/qbf/REPORT.md) ·
[tutorial, part 3](docs/tutorial/3-qbf.md)

## Examples

Every example is also part of the test suite.

| Example | Problem |
|---|---|
| [`tutorial/library`](examples/tutorial/library/) | The tutorial's running example: a library desk with loans, holds and notices |
| [`astar`](examples/astar/) | A* path planning on a grid with walls and no corner cutting |
| [`map_coloring`](examples/map_coloring/) | Three-colouring by backtracking, with truth maintenance as the undo |
| [`agent_guard`](examples/agent_guard/) | The spec's AGENTS.md enforcement program: hooks, verdicts, approvals, judgments |
| [`project_schedule`](examples/project_schedule/) | Critical Path Method scheduling with business-day calendars |
| [`monkey_bananas`](examples/monkey_bananas/) | Means-ends planning: the classic OPS5 benchmark |
| [`schank`](examples/schank/) | Schank & Abelson scripts: story understanding with default inference and expectation failures, one generic machine running $RESTAURANT and $BUS |
| [`script_planner`](examples/script_planner/) | Goal-driven planning from a library of Schank-style scripts: cheapest feasible script, next-action selection, and replanning on failure |
| [`travel_planner`](examples/travel_planner/) | Trip planning as a tree of leg scripts: cheapest chain by relaxation, subgoals, execution, and replanning on failure, checked against Dijkstra up to 12,000 legs |
| [`travel_team`](examples/travel_team/) | The travel planner over Linda: a planner agent writes tasks, a pool of worker agents takes them and reports back, and cancellations replan at a safe point with `inp` as the arbiter |
| [`htn_planner`](examples/htn_planner/) | Hierarchical task networks: compound tasks decomposed by competing methods of several ordered subtasks, cheapest decomposition by relaxation, the plan read off as a tree; checked against exhaustive search |
| [`htn_state`](examples/htn_state/) | HTN planning in a changing world: operators with preconditions, effects and a budget, methods applicable only to the world at that point; checked against an exhaustive search and a plan replay |
| [`htn_params`](examples/htn_params/) | HTN with task parameters: `reach(B)` written once with variables and grounded by rules from a network's facts, using the `match`/`subst`/`variables` built-ins; the grounded library equals the generated one, fact for fact |
| [`htn_travel`](examples/htn_travel/) | The travel planner on stateful HTN: fares and a budget, a day pass that pays for itself only sometimes, a passport needed to fly; checked against Dijkstra over the world graph |
| [`tsp`](examples/tsp/) | Exact travelling salesman: nearest neighbour → 2-opt → branch and bound |
| [`linda`](examples/linda/) | A bag of tasks on the Linda service, with `.pred` workers, master and monitors |
| [`jobshop`](examples/jobshop/) | Job-shop scheduling by machine agents cooperating through a Linda space: distributed Shifting Bottleneck, token race, tabu auction ([tutorial](docs/tutorial/4-jobshop.md)) |
| [`qbf`](examples/qbf/) | Quantified Boolean formulas decided by `.pred` agents cooperating through a Linda space, with checked certificates ([report](examples/qbf/REPORT.md)) |
| [`linda_v1`](examples/linda_v1/) | A minimal Linda with only `out`, `in`, `rd` and `eval` |

## Development and CI

The reproducible contributor environment is Python 3.12 on Linux. From the
repository root:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip check
python -m pytest tests -q
```

`requirements.txt`, `requirements-dev.txt`, and `requirements-audit.txt` contain
complete dependency closures and SHA-256 hashes for selected PyPI wheels. The
supported lock target is CPython 3.12 on glibc Linux x86_64 (Ubuntu 24.04 CI).
Source builds and other platforms are deliberately excluded from these locks.
Use `--require-hashes` for installs; runtime-only installs use `requirements.txt`.
See [dependency maintenance](docs/dependency-locks.md) for updates and provenance.

The commands above run from the source checkout. `pyproject.toml` also builds a
wheel (`python -m build`) that carries the compiler, runtime, judgment worker and
the Linda service with its `.pred` space; the examples and tests stay
in the repository. GitHub Actions
uses this same dependency set and requires no application secrets.

Dependency vulnerability checks run on PRs, pushes, and each Monday using the
separate `requirements-audit.txt` tool environment:

```sh
python3.12 -m venv .venv-audit
.venv-audit/bin/python -m pip install --require-hashes -r requirements-audit.txt
.venv-audit/bin/python tools/audit_dependencies.py
```

The report covers both runtime and contributor pins, coalesces advisory aliases,
and fails on either known vulnerabilities or scanner/report failures. A clean
Python package audit does not establish coverage of bundled native libraries.
The runtime wheel/native component inventory and monthly upstream review process
are in [native dependency maintenance](docs/security/native-maintenance.md).
CI checks installed binary hashes against that inventory independently of the
Python advisory scan and native behavior tests. Source-to-binary provenance and
native advisory matching remain explicitly incomplete.

There are no permanent advisory suppressions; document and review any future
exception with an owner and expiry. Scanner failures must not be waived as a
clean audit. The checks also run weekly.

Maintain dependencies through reviewed changes to `requirements/*.in`, regenerate
locks with `python tools/lock_dependencies.py`, then validate in fresh environments.
Keep scanner tooling separate. Actions use immutable commit SHAs. Hash checking
protects artifact integrity; it does not establish that a package is safe.

## License

Predicate is dual-licensed. It is free software under the
[GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`), and a
commercial license is available from Voicegap Inc. for uses the AGPL does not fit.
See [`LICENSING.md`](LICENSING.md) for what each covers, and
[`CONTRIBUTING.md`](CONTRIBUTING.md) for the contributor agreement that keeps dual
licensing possible. Credits to SHOP and SHOP3, which the planning examples were
verified against, are in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
