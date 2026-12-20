# Predicate

> Predicate is a rule language for agent instructions (`.pred`), a compiler from `.pred` to
> Python, a runtime that executes compiled programs on a Rete-based rule engine, and Linda,
> a tuple-space service written in `.pred` through which agents coordinate. This file is
> both `AGENTS.md` and `llms.txt`: the two are identical.

It tells you how to work in this repository, how to write `.pred` programs, how to make
`.pred` agents coordinate through Linda, and what each example shows. The full reference is
the [language specification](docs/pred-language-spec.md); the
[tutorial](docs/tutorial/1-the-language.md) teaches the same material by building one program.

## Why an agent would use Predicate

Predicate is agent-first: it is built to carry an agent's instructions. Most such
instructions are already shaped like a rule: *when* these conditions hold, *then* do or
forbid this.

Written as `.pred` rules, an instruction is code that the engine runs the same way every
time, instead of prose the agent has to keep in memory or in a prompt and interpret
again on each run. The rules are typed and checked, they come with tests written in the
language, and truth maintenance withdraws a derived fact when its reasons go away. When
you are given instructions to enforce, or a procedure that must give the same result
every time, put them in rules.

### The judgment layer (System One)

Some instructions genuinely need judgment: "the body explains why", "this test's
expectation is wrong". Do not settle those in the rules, and do not leave them to the
model unchecked. Declare a **judgment** and let a rule `ask` it. The judgment service
asks the model over a System One interface (typed questions in, probabilities out) and
computes the confidence itself from the model's probabilities. The answer comes back as
a fact, and `judged` matches it only when the confidence meets the calibrated threshold.
If the service cannot answer, it abstains, and the program's own rules decide what
happens next. Asking never blocks.

There are three response types:

| Type | Use it for |
|---|---|
| `yesno` | A question with a yes or no answer |
| `choice[a, b, c]` | Picking one of a fixed set of options; `permute n` abstains if the answer changes with the option order |
| `score[1..5]` | Rating against an ordinal rubric |

A judgment can lead to `Warn`, `Note`, `Advice`, `Escalate` or a `ReviewRequest`, but it
can never be the only thing behind a `Deny` (`P0410`). If you are writing rules that
enforce an instruction, keep hard refusals in the rules.

## Working in this repository

- **Target:** CPython 3.12 on Linux x86_64. Dependency locks (`requirements*.txt`) are
  hash-pinned for that target; install with `--require-hashes`.
- **Setup:** `python -m pip install --require-hashes -r requirements-dev.txt`
- **Check, test, run one project:**
  ```sh
  python -m predicate check examples/astar     # parse, type-check, lint
  python -m predicate test  examples/astar     # the project's own tests
  python -m predicate run   examples/astar --facts examples/astar/data/maze.facts
  ```
- **Whole suite:** `python -m pytest tests -q`. Every example is part of it.
- **Linda:** `python -m linda serve --port 8765` (an open development server) and
  `python -m linda test` (the space's own `.pred` tests).
- **Never commit** `.predicate/` build directories; they are generated on every build.
- **Layout:** `predicate/` compiler and runtime · `predicate/judge/` the judgment worker ·
  `linda/` the Linda host, with its space in `linda/space/` · `examples/` · `docs/` ·
  `tests/` · `tools/`.
- **Wording:** describe the engine as a Rete-based rule engine. CLIPS is named where the
  implementation, dependencies or licensing need it.

## Writing `.pred`

### A project

```
my_project/
  predicate.toml
  rules/*.pred          modules: templates, rules, functions, tests
  rules/*.test.pred     more tests
  data/*.facts          input for `predicate run`, one fact literal per line
```

```toml
[project]
name = "library"

[engine]
focus = ["loans", "notices"]   # modules run in this order
budget = 10000                 # at most this many rule firings per run
```

### Templates: every fact has a declared shape

```pred
template Book: state, input   { isbn: str; title: str; key (isbn) }
template Loan: state, input   { isbn: str; member: str; due: int }
template Returned: event, input { isbn: str }
template Offer: state, output { isbn: str; member: str }
```

- **Kind:** `state` facts stay until retracted; `event` facts describe one occurrence and
  are removed once the host has processed them.
- **Flow:** `input` facts come from outside (host, test, facts file); `output` facts are
  read by the outside; a template with neither is internal.
- **`key (…)`** makes slots an identity: a second fact with the same key and different
  values is an error.
- **Types:** `str`, `int`, `float`, `bool`, `list[T]`, `tuple[A, B]`, `map[K, V]`, and
  `path`, `glob`, `duration`. Slots may have defaults (`lease: int = 0`).

### Rules

```pred
rule on_shelf
when
  Book(isbn: b)          ## binds b
  not Loan(isbn: b)      ## second use of b is a join: no loan of *this* book
  not Offer(isbn: b)
then
  assert OnShelf(isbn: b)
end
```

- Unmentioned slots are unconstrained. `l = Loan(…)` names the matched fact so actions can
  `retract l` or `modify l(due: d + 14)`.
- `check t > d` tests bound values; simple comparisons run in the matcher.
- Slot tests: `since: < s`, `status: s & != "ok"`, plus `contains`, `under`, `matches`.
- Also available: `exists …`, `forall A(…) => B(…)`, and `any { … } or { … }`.

**Truth maintenance is the default.** A fact asserted by a rule is supported by what the
rule matched (and by the absence of what it negated); when that support goes, the engine
retracts it. Write `assert … keep` for decisions and records that must outlive their causes.

| action | effect |
|---|---|
| `assert T(…)` | add a fact, logically supported |
| `assert T(…) keep` | add a fact that stays |
| `retract f` | remove the fact bound to `f` |
| `modify f(slot: e)` | replace `f` with a new version |
| `for x in xs { … }`, `if c { … } else { … }` | repeat or choose actions |

Actions are pure: computed from the match, then applied in order.

### Functions, constants, and their tests

```pred
const GRACE: int = 3
fn fine(days: int) -> int = if days <= GRACE then 0 else min(20, days - GRACE)

test pred fine {
  fine(2) == 0
  fine(40) == 20
}
```

A function body is one expression: arithmetic, `if … then … else`, `let x = e in body`,
comprehensions (`[f(x) for x in xs if c]`, `any`, `all`, `count`), `fold(xs, init, (acc, x) => …)`,
tuples, string interpolation (`"{who} owes {fine(n)}"`) and built-ins (`len`, `min`, `max`,
`sum`, `sorted`, `range`, `slice`, `split`, `join`, `starts_with`, `str`, `int`, …). There is
no recursion and no unbounded loop, so every function terminates. Python functions can be
declared as `extern` (spec §8.3).

### Modules, focus, salience

- `module notices` starts a module; `use loans.*` imports another module's names.
- `focus = [...]` in `predicate.toml` pushes modules on a stack; a module's rules fire while
  it is on top and has matches. Use modules as phases.
- `module m (strategy: recency)`; also `breadth`, `means_ends`, `lex`, `specificity`.
- Salience bands, highest first: `sense`, `guard`, `obligation`, `procedure` (default),
  `advice`, `cleanup`. Write `salience sense` after the rule name.
- **Put rules that derive facts in a higher band than rules that act on them**; lint `L0504`
  flags the cases that matter.

### Tests

```pred
test "a late notice disappears when the book comes back" {
  given {
    Book(isbn: "1", title: "Dune")
    Member(id: "ana", name: "Ana")
    Loan(isbn: "1", member: "ana", due: 10)
    Today(day: 15)
  }
  run
  expect output Notice(member: "ana", text: "Ana: 'Dune' is 5 days late; fine 2")
  hook desk { Returned(isbn: "1") }
  expect no Notice(member: "ana")
}
```

`given`, `run`, `hook name { … }` (process one event as a host would), `assert`/`retract`,
`expect T(…)`, `expect no T(…)`, `expect output T(…)`, `expect fired m.r1, m.r2`,
`expect order …`, `expect quiescent`.

### Judgments: questions only a model can answer

Declare a `judgment` (`yesno`, `choice` or `score`), request it with
`ask j(about: k, state: {…})` in an action, and match the answer with
`judged j(about: k) == yes` or `abstained j(about: k)`. Asking never blocks; the answer
arrives later as a fact. A judgment worker answers requests (`docs/judgment-worker.md`).

### Idioms

- **Minimum by negation:** `h = Hold(isbn: b, since: s)` with `not Hold(isbn: b, since: < s)`
  selects the oldest hold, with no sort and no loop.
- **A decision ends its own trigger:** assert the decision with `keep` and let it falsify
  the rule's own condition, so it fires once.
- **Procedures as control facts:** a `phase` slot moved forward with `modify` (spec §9.4).
- **Search:** keep the frontier in facts, choose the best by negation, prune by asserting
  bounds; see `examples/astar` and `examples/tsp`.

### Before you finish

Run `python -m predicate check` and `python -m predicate test` on the project. Fix every
error and read every lint: they point at real bugs (self-looping `modify` `L0501`, state
asserted from an event without `keep` `L0302`, derived state read before it is complete
`L0504`).

## Coordinating agents with Linda

Agents coordinate only through tuples in a shared space; none calls another directly.

| op | meaning |
|---|---|
| `out(t)` | store a tuple |
| `in(p)` / `rd(p)` | take / read a matching tuple; block until one exists |
| `inp(p)` / `rdp(p)` | like `in` / `rd`, but answer `none` instead of blocking |
| `eval(t)` | the server computes eval fields with `.pred` functions, then stores the tuple |
| `event(p, lease)` | subscribe: every matching tuple is delivered as a copy; leases in ms |
| `renew(sub, lease)`, `unevent(sub)` | extend or end your subscription |
| `claim(type)` | only you may `out`/`eval` tuples whose first field is `type` |
| `cancel(rid)` | withdraw one of your own blocked requests |

A pattern field is a value or a formal (`{"?": "int"}`, `"str"`, `"float"`, `"bool"`,
`"any"`). Which matching tuple `in` gets is unspecified; blocked takers are served
longest-waiting first.

### A `.pred` agent

An agent is a `.pred` program that talks to the space through facts. Start from
[`examples/linda/client/rules/vocab.pred`](examples/linda/client/rules/vocab.pred):

| template | flow | meaning |
|---|---|---|
| `Op(tag, op, fields, args, target, lease, existing)` | output | a request; the runner sends it and retracts the fact |
| `Reply(tag, status, fields)` | input | the answer to the `Op` with that tag |
| `Event(sub, kind, fields, seq)` | input | a subscription notification (`match` or `expired`) |
| `Tick(now)` | event | server-clock milliseconds, for renewing leases |
| `Done(summary)` / `Failed(tag, status)` | output | finished / an error to report |

Fields are `(kind, text)` pairs: `int_f(3)`, `str_f("task")`, `any_int()`, `eval_f("fib")`,
and `int_at(fields, i)` to read one back. A worker that takes a task and puts back its
square:

```pred
rule work
when
  Role(name: "worker")
  r = Reply(tag: "task", status: "ok", fields: f)
  check int_at(f, 1) >= 0
  w = Worker(phase: "waiting", done: k)
then
  retract r
  modify w(phase: "idle", done: k + 1)
  assert Op(tag: "result-" + str(int_at(f, 1)), op: "out",
            fields: [str_f("result"), int_f(int_at(f, 1)), int_f(int_at(f, 2) * int_at(f, 2))]) keep
end
```

Run it with `linda.run_program(server, transport, program, facts, name)` (`transport` is
`"ws"` or `"rest"`); between messages the engine runs to quiescence. For reproducible
experiments, drive `linda.Space(linda.load_space_program(), clock=lambda: 0)` in-process
instead of a server, as `examples/qbf` does.

### Coordination patterns in the examples

- **Bag of tasks:** a master `out`s tasks, workers `in` them and `out` results
  (`examples/linda`).
- **Optimistic lock:** whoever takes the token with `inp` commits the move; everyone else
  sees `none` (`examples/jobshop`, `examples/travel_team`).
- **Single writer:** `claim` a tuple type so no other agent can forge it (`examples/qbf`,
  `examples/travel_team`).
- **Subscriptions:** `event` with a lease and `renew` on `Tick`, to react to tuples
  without taking them (`examples/linda` monitor, `examples/jobshop`).
- **Sealed-bid auction:** every agent `out`s a bid, a coordinator awards one per round
  (`examples/jobshop`).

### Deployment

Spaces run in the server process: serve only trusted, terminating rule programs. For
shared use, run `python -m linda serve --profile production --keys keys.json` with TLS
(`--cert`/`--key`, or `--trusted-proxy --public-origin …`) and cap the server's CPU and
memory with OS limits. Keys grant named spaces (`/v1/s/{space}/{op}`); create them with
`python -m linda keys new`. Details: [`docs/linda.md`](docs/linda.md),
[`docs/linda-resources.md`](docs/linda-resources.md).

## Examples

Every example is a project under `examples/` and part of the test suite.

| Example | What it shows |
|---|---|
| `tutorial/library` | The tutorial's program: loans, holds and notices; truth maintenance, `keep`, modules |
| `astar` | A* path planning on a grid: search state as facts |
| `map_coloring` | Three-colouring by backtracking, with truth maintenance as the undo |
| `agent_guard` | Enforcing an `AGENTS.md`: tool-call hooks, verdicts, approvals, judgments |
| `project_schedule` | Critical Path Method with business-day calendars |
| `monkey_bananas` | Means-ends planning, the classic production-system benchmark |
| `schank` | Story understanding with Schank & Abelson scripts: defaults and expectation failures |
| `script_planner` | Goal-driven planning from a script library, with replanning on failure |
| `travel_planner` | Trip planning as a tree of leg scripts, checked against Dijkstra |
| `travel_team` | The travel planner over Linda: a planner agent and a pool of workers, `inp` as arbiter |
| `htn_planner`, `htn_state`, `htn_params`, `htn_travel` | Hierarchical task networks: methods, a changing world, parameterised tasks, budgets |
| `shop3` | A reimplementation of the SHOP3 planner's core, checked against real SHOP3 runs |
| `tsp` | Exact travelling salesman: nearest neighbour, 2-opt, branch and bound |
| `linda` | A bag of tasks over Linda: `.pred` workers, master, monitor and `eval` user |
| `linda_v1` | A minimal Linda with only `out`, `in`, `rd` and `eval` |
| `jobshop` | Job-shop scheduling by machine agents: distributed Shifting Bottleneck, token race, tabu auction |
| `qbf` | Quantified Boolean formulas decided by cooperating agents, with checked certificates |

## Documentation

- [Language specification](docs/pred-language-spec.md): syntax, types, rules, actions,
  functions, modules, judgments, tests, execution semantics, lints.
- [Tutorial](docs/tutorial/README.md): the language; the travelling salesman; QBF with
  cooperating agents; job-shop scheduling with machine agents.
- [Compiler notes](docs/compiler.md): how programs become engine rules.
- [Install](docs/install.md) · [Judgment worker](docs/judgment-worker.md) ·
  [Testing](docs/testing.md)
- [Linda](docs/linda.md) · [Linda admission budgets](docs/linda-resources.md) ·
  [Host capabilities](docs/host-capabilities.md)
- [Licensing](LICENSING.md): AGPL-3.0-only, with a commercial option from Voicegap Inc.
