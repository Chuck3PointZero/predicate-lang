# Part 1: The `.pred` language

This part teaches the language by building one small program: the circulation desk of a
library. It tracks books, loans and holds, sends notices, and decides who gets a returned
book. Every snippet comes from
[`examples/tutorial/library`](../../examples/tutorial/library/), a complete project whose
tests run in the repository's test suite.

You will learn: facts and templates, rules, joins and negation, truth maintenance,
functions, events and hooks, decisions that stick, modules and focus, tests, and the
command line.

## 0. The idea

A `.pred` program is a set of **rules** over a working memory of **facts**. A rule says
*when* some facts exist (and others don't), *then* do something. The engine keeps a
match of every rule against every fact up to date (a Rete network, run by CLIPS). It
fires one matching rule at a time and stops when no rule matches: that state is called
**quiescence**.

You do not write loops that look for work. You describe situations, and the engine finds
them as facts change. Four things set `.pred` apart from the classic production systems
(OPS5, CLIPS) it descends from:

- **Typed templates.** Every fact has a declared shape, and the checker rejects a rule
  that misspells a slot or compares an `int` with a `str`.
- **Truth maintenance by default.** A derived fact disappears by itself when its reasons
  do.
- **A pure expression language.** Functions are total, and they are tested in place.
- **Tests are part of the language.**

## 1. A project

```
examples/tutorial/library/
  predicate.toml
  rules/loans.pred        the desk
  rules/notices.pred      what members are told
  rules/library.test.pred tests
  data/desk.facts         input for `predicate run`
```

```toml
[project]
name = "library"

[engine]
focus = ["loans", "notices"]   # modules run in this order (§7)
budget = 10000                 # at most this many rule firings per run
```

The command line:

```sh
python -m predicate check examples/tutorial/library      # parse, type-check, lint
python -m predicate test  examples/tutorial/library      # run the tests
python -m predicate run   examples/tutorial/library --facts examples/tutorial/library/data/desk.facts
```

## 2. Facts and templates

A **template** declares a kind of fact:

```pred
template Book: state, input   { isbn: str; title: str; key (isbn) }
template Member: state, input { id: str; name: str; key (id) }
template Loan: state, input   { isbn: str; member: str; due: int }
template Hold: state, input   { isbn: str; member: str; since: int }
template Today: state, input  { day: int }
```

Each template has two properties.

- **Kind.** A `state` fact stays until something retracts it. An `event` fact describes
  one occurrence and is removed when the host finishes processing it (§5).
- **Flow.** `input` facts may come from outside the program (the host, a test, a facts
  file). `output` facts are read by the outside. A template with neither is internal.

`key (isbn)` makes `isbn` an identity: asserting a second `Book` with the same isbn but a
different title is an error, not a silent duplicate.

Slots are typed: `str`, `int`, `float`, `bool`, `list[T]`, `tuple[A, B]`, `map[K, V]` and
a few domain types (`path`, `glob`, `duration`). A value of the wrong type is rejected
when the fact is asserted.

## 3. The first rule

```pred
## Derived facts: true exactly while their conditions hold.
template OnShelf: state { isbn: str }

rule on_shelf
when
  Book(isbn: b)
  not Loan(isbn: b)
  not Offer(isbn: b)
then
  assert OnShelf(isbn: b)
end
```

Reading it:
- `Book(isbn: b)` matches any book and **binds** `b` to its isbn.
- `not Loan(isbn: b)` uses `b` again. A variable's second occurrence is a **join**:
  there must be no loan *of that book*.
- `not Offer(isbn: b)` adds that the book must not be set aside for someone (§6).
- When all three hold, the rule asserts `OnShelf`.

Slots you don't mention are unconstrained: `Book(isbn: b)` ignores the title.

## 4. Truth maintenance

There is no rule that removes `OnShelf` when a book is lent out, and none is needed. A
fact asserted by a rule is **logically supported** by the facts the rule matched and by
the absence of the facts it negated. When a `Loan` for the book appears, the support is
gone, and the engine retracts `OnShelf` itself.

The test shows it:

```pred
test "a book with no loan is on the shelf" {
  given {
    Book(isbn: "1", title: "Dune")
  }
  run
  expect OnShelf(isbn: "1")
  assert Loan(isbn: "1", member: "ana", due: 10)
  run
  expect no OnShelf(isbn: "1")
}
```

This is the default because most derived facts should follow their causes ("on the shelf",
"overdue", "blocked"). When a fact must outlive its reasons, such as a decision or a
record, write `assert … keep` (§6).

## 5. Computing: `check`, functions, constants

A loan is overdue once today is past its due day:

```pred
template Overdue: state { isbn: str; member: str; days: int }

rule overdue
when
  Loan(isbn: b, member: m, due: d)
  Today(day: t)
  check t > d
then
  assert Overdue(isbn: b, member: m, days: t - d)
end
```

`check` is a condition on bound values. Simple comparisons like `t > d` run natively in
the matcher; anything else is an expression. Expressions can call **functions**:

```pred
const GRACE: int = 3

## The fine for a loan this many days late.
fn fine(days: int) -> int = if days <= GRACE then 0 else min(20, days - GRACE)
```

A function body is one expression. The language has:
- arithmetic and comparisons;
- `if … then … else`;
- `let x = e1, y = e2 in body`;
- comprehensions: `[f(x) for x in xs if c]`, `any(…)`, `all(…)`, `count(…)`;
- `fold(xs, init, (acc, x) => …)`;
- tuples and their destructuring;
- built-ins such as `len`, `min`, `max`, `sum`, `sorted`, `range`, `slice`, `split` and
  `join`.

There is no recursion and no unbounded loop, so every function terminates. Functions are
tested where they are written:

```pred
test pred fine {
  fine(2) == 0
  fine(3) == 0
  fine(5) == 2
  fine(40) == 20
}
```

Each line of a `test pred` block must be true.

## 6. Events, hooks, and decisions that stick

A book coming back is an occurrence, not a lasting state, so it is an `event`:

```pred
## Something that happens at the desk: a book comes back.
template Returned: event, input { isbn: str }

rule returned
  salience sense
when
  Returned(isbn: b)
  l = Loan(isbn: b)
then
  retract l
end
```

`l = Loan(…)` names the matched fact so the action can `retract` it. Removing the loan is
enough to put the book back on the shelf (§4).

Who gets a returned book is a **decision**: once made, it should not be undone when the
facts that led to it change. Use `keep`:

```pred
## A decision the desk has made, and keeps.
template Offer: state, output { isbn: str; member: str }

## A book on the shelf goes to whoever has held it longest.
rule offer
when
  OnShelf(isbn: b)
  h = Hold(isbn: b, member: m, since: s)
  not Hold(isbn: b, since: < s)
then
  retract h
  assert Offer(isbn: b, member: m) keep
end
```

Two idioms are packed in here:

- **Choosing the minimum by negation.** `not Hold(isbn: b, since: < s)` says no hold on
  this book is older. There is no sort and no loop: the matcher keeps this true for exactly
  one hold.
- **A decision ends its own trigger.** The `Offer` makes `on_shelf`'s `not Offer(isbn: b)`
  false, so `OnShelf` goes away by truth maintenance. Retracting the hold means it is not
  offered twice.

The action language is small:

| action | effect |
|---|---|
| `assert T(…)` | add a fact, logically supported |
| `assert T(…) keep` | add a fact that stays |
| `retract f` | remove the fact bound to `f` |
| `modify f(slot: e)` | replace `f` with a new version |
| `for x in xs { … }`, `if c { … } else { … }` | repeat or choose actions |

The actions are pure: they are computed from the match, and then applied in order.

## 7. Modules, focus, and salience

Notices live in their own module:

```pred
# What the desk tells its members.
module notices
use loans.*

template Notice: state, output { member: str; text: str }

rule late_notice
when
  Overdue(isbn: b, member: m, days: n)
  check fine(n) > 0
  Book(isbn: b, title: t)
  Member(id: m, name: who)
then
  assert Notice(member: m, text: "{who}: '{t}' is {n} days late; fine {fine(n)}")
end

rule offer_notice
when
  Offer(isbn: b, member: m)
  Book(isbn: b, title: t)
  Member(id: m, name: who)
then
  assert Notice(member: m, text: "{who}: '{t}' is waiting for you") keep
end
```

A few things to notice:

- **Interpolation.** `"{who} …"` inserts an expression's value into a string.
- **A notice that tracks the facts.** The late notice is logically supported, so it
  disappears when the book is returned. The offer notice is kept: it records something the
  desk said.
- **`use loans.*`** imports the other module's names (templates, functions, constants).

**Focus.** `predicate.toml` lists `focus = ["loans", "notices"]`: each run pushes this
sequence on a stack. A module's rules fire while it is on top of the stack and has
matches; then it is popped and the next module runs. Modules are how a program is split
into phases. Part 2's TSP solver is five of them in a row.

**Strategy.** Each module picks the order among its own matches with
`module m (strategy: recency)`:
- `recency` fires the newest match first;
- `breadth` fires the oldest first;
- `means_ends` is for goal-driven programs;
- `lex` and `specificity` are the remaining options.

**Salience.** Inside a module, a rule's band comes first, ahead of its strategy:

| band | use for |
|---|---|
| `sense` | bookkeeping that keeps derived state current |
| `guard` | checks that must win, such as conflicts and refusals |
| `obligation` | things that must happen once their conditions hold |
| `procedure` | the default: ordinary steps |
| `advice` | suggestions |
| `cleanup` | what runs when nothing else can |

`returned` is in `sense` so a returned book is processed before anything else. The
general rule: put rules that *derive* facts in a higher band than rules that *act* on
them. A derived fact only exists once its rule has fired, so a rule in the same band may
see the derived state half-built. Lint `L0504` points out the cases that matter. Part 3
shows the bug it was written for.

## 8. Tests

Tests use the same fact syntax as the program:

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
  expect OnShelf(isbn: "1")
}
```

| statement | meaning |
|---|---|
| `given { … }` | start with these facts |
| `run` | run to quiescence |
| `hook name { … }` | process one event exactly as a host would: assert it, run, then remove the event facts |
| `assert …` / `retract …` | change working memory between runs |
| `expect T(…)` / `expect no T(…)` | a matching fact exists / does not exist |
| `expect output T(…)` | an output fact was produced by the last run |
| `expect fired m.r1, m.r2` / `expect order …` | which rules fired, and in what order |
| `expect quiescent` | the last run finished (not stopped by the budget) |

```
$ python -m predicate test examples/tutorial/library
  library  fine .............................................. ok
  library  a book with no loan is on the shelf ............... ok  (1 firing, 0.01s)
  library  a late notice disappears when the book comes back ... ok  (4 firings, 0.01s)
  library  the longest-waiting hold gets the returned book ... ok  (4 firings, 0.01s)
4 passed · 0 failed
```

## 9. Running a program, and reading its mistakes

A facts file holds one fact literal per line (`data/desk.facts`):

```pred
Book(isbn: "1", title: "Dune")
Book(isbn: "2", title: "Emma")
Member(id: "ana", name: "Ana")
Member(id: "bo", name: "Bo")
Loan(isbn: "1", member: "ana", due: 10)
Hold(isbn: "2", member: "bo", since: 3)
Today(day: 16)
```

```
$ python -m predicate run examples/tutorial/library --facts examples/tutorial/library/data/desk.facts --trace
  fire loans.overdue
  fire loans.on_shelf
  fire loans.offer
  fire notices.offer_notice
  fire notices.late_notice
  Offer(isbn: "2", member: "bo")
  Notice(member: "bo", text: "Bo: 'Emma' is waiting for you")
  Notice(member: "ana", text: "Ana: 'Dune' is 6 days late; fine 3")
quiescent · 5 firings
```

`run` prints the output facts at quiescence. Emma was on the shelf, so the rule `offer` gave
it to Bo at once, and Ana's book is six days late.

The checker catches mistakes before anything runs. Misspell a template and compare a
number with a string:

```
$ python -m predicate check …
error[P0322]: `>` cannot order int and str
  --> rules/loans.pred:38:11
   |
38 |   check t > "d"
   |           ^

error[P0213]: unknown template `Lone`
  --> rules/loans.pred:28:7
   |
28 |   not Lone(isbn: b)
   |       ^^^^
   = help: did you mean `Loan`?
```

Lints warn about likely bugs:
- a rule that may loop on its own `modify` (`L0501`);
- a state fact asserted from an event without `keep` (`L0302`);
- a search rule whose order a counter will destroy (`L0503`, Part 2);
- a rule that acts on derived state before the rules deriving it have fired (`L0504`,
  Part 3).

The full catalog is in the spec's §14.4.

## 10. Where to go next

- [The language specification](../pred-language-spec.md) has everything this part skips:
  `exists` and `forall`, `any { … } or { … }`, slot tests such as `contains`, `under` and
  `matches`, `extern` functions written in Python, judgments, verdicts, and the exact
  execution semantics.
- [`docs/compiler.md`](../compiler.md) explains how a program becomes CLIPS rules.

## Exercises

1. **Renewals.** Add a `Renewed` event that pushes a loan's due day forward by 14. Which
   fact do you `modify`? What happens to an `Overdue` fact for that loan, and why don't you
   have to remove it?
2. **Blocked members.** A member with any loan more than 10 days late may not receive
   offers. Add a derived `Blocked` fact and use it in `offer`. Write a test where the first
   hold belongs to a blocked member. Who should get the book, and does your rule agree?
   (Look again at `not Hold(isbn: b, since: < s)`.)
3. **A daily summary.** Add an output `Summary(on_shelf: int, on_loan: int)`. The language
   has no aggregate over facts. One approach is a `cleanup` rule that runs once nothing
   else can. What do you count, and how do you make sure it runs only once?
