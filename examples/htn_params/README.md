# HTN with task parameters

[`htn_travel`](../htn_travel/) plans a trip with a budget, a day pass and a passport, but its library is a generated, 108-line
list of ground operators and methods, because a task such as `reach_CITY` has no parameter: there is one `reach_X` per place
and one method per place per leg. This example writes the same thing **once, with variables**, and lets rules ground it.

```bash
python -m predicate check examples/htn_params
python -m predicate test  examples/htn_params
python -m pytest tests/test_htn_params.py tests/test_language_terms.py
```

## The language feature

Three built-ins ([spec §8.5](../../docs/pred-language-spec.md)) on **terms**, strings of `:`-separated tokens such as
`"reach:CITY"` or `"leg:bus:HOME:STN"`. In a pattern, `?B` is a variable and a lone `?` matches anything.

| | |
|---|---|
| `match(pattern, term[, bindings])` | the bindings under which the pattern equals the term, extending `bindings` if given; undefined if they differ |
| `subst(term, bindings)` | the term with each variable replaced; undefined if one has no binding |
| `variables(term)` | the variable names a term uses |

They are pure, always terminate, and change nothing about how rules are matched. `match` is one-way, and a variable that occurs
twice must agree, so `match("road:?A:?A", "road:X:Y")` is undefined. Because an undefined `let` discards the match, a rule that
matches a pattern simply does not fire for the facts that do not fit. Carrying `bindings` from one `match` to the next is how a
rule joins several facts on a shared variable.

## Schemas

[`rules/htn.ground.pred`](rules/htn.ground.pred) adds two templates, `MethodSchema` and `OperatorSchema`, and the rules that
ground them. A schema has `static` patterns, matched one at a time against `Static` facts (facts no operator changes: a place
exists, a leg exists), carrying the bindings in a `Partial`. Every consistent way of matching all of them gives one ground
`Method` or `Operator`, built with `subst`. The search rules (`vocab.pred`, `htn.pred`) are the stateful HTN planner's, byte for
byte, and never see a variable.

The whole routing logic of the demo ([`domain/schemas.pred`](domain/schemas.pred)), 31 lines:

```pred
MethodSchema(id: "reach_here:?B", task: "reach:?B", static: ["place:?B"], pre: ["at:?B"])
MethodSchema(id: "reach_via:?M:?A:?Z:?B", task: "reach:?B", static: ["place:?B", "leg:?M:?A:?Z:?:?:?"],
             pre: ["at:?A"], subs: ["?M:?A:?Z", "reach:?B"])
```

"To reach B: be there already, or take some leg from where you are and then reach B." With the network as one-line facts
([`domain/demo.pred`](domain/demo.pred)): `Static(fact: "leg:bus:HOME:STN:8:3:passok")`.

A schema is checked before it is used. A method must have every variable it uses bound by a static pattern and named in its
`id`; an operator's `name` must name the variables of its `pre`, `add` and `del`. A schema that fails is never started and is
reported as a `BadSchema` with the reason.

## Validation

- **The grounded library is the generated one.** `tests/test_htn_params.py` compares the grounded operators and methods *fact for
  fact* with the generator's, on the demo, on 14 random networks, and on a 12-place network (names mapped between the two
  spellings): 14 operators and 85 methods on the demo, the same set.
- **So it plans the same.** The demo's 14 budgets and the 14 random cases (three trips each) are compared with the Dijkstra over
  the world graph that already checks `htn_travel`, and each plan is replayed step by step.
- **The builtins**, `tests/test_language_terms.py` (22 tests): matching, repeated variables, extending bindings, undefined results,
  a round trip (match then substitute gives the term back), their use in functions and in a rule that joins two facts, and the
  type checker (arity, argument types, result types). Making `match` ignore the bindings it is given, skip the agreement check on
  a bound variable, or make `subst` lenient each fails tests.
- **Diagnostics**: unbound variables, an id or name that leaves a variable out, a good schema alongside a bad one, a shared
  variable acting as a join (`domain/bad.test.pred`).

## Size

| Network | Static facts | Written by hand | Ground library |
|---|---|---|---|
| demo (5 places, 9 legs) | 14 | 31 lines of schemas | 14 operators, 85 methods (108 generated lines) |

Grounding cost, from the same schemas (random networks):

| Places | Legs | Operators | Methods | Time |
|---|---|---|---|---|
| 6 | 16 | 22 | 150 | 0.1 s |
| 20 | 46 | 58 | 1,220 | 0.6 s |
| 40 | 81 | 105 | 4,320 | 2.8 s |

The ground library is as large as the generated one: methods still grow as places times legs. The difference is what a person writes and
reads, and that the library is grounded by the engine rather than by a script outside it.

## What building it found

- **A lint caught a real race.** My first version derived a `Checked` fact from the absence of a `BadSchema`, and started
  grounding from it. `L0504` pointed out that nothing guaranteed the diagnosis was complete first. Validity is now a pure `check`
  inside the rules that begin grounding, and `BadSchema` is only a report that nothing waits on.
- **My own diagnostic caught an over-strict rule.** It rejected the operator schemas because their names did not mention the cost
  and fare variables. Those are read off the same leg, so the name need not name them (and a clash would be a key conflict).
- **Operator schemas needed an `id`.** I keyed them by the name pattern, but several schemas legitimately produce the same pattern.
- **Every test sees every module's facts**, so a test schema that produced an operator the demo schemas also produce collided with
  it. The engine's key-conflict error is how that showed up.

## Limits

- **Variables are bound by static facts, once, when the library is grounded.** They are not bound during the search from the
  world as it changes, which is what a full HTN planner does ("any item I am carrying"). A precondition on the changing world
  is therefore ground by the time the search sees it.
- **A term is a string of tokens**, and a token cannot contain `:`. Numbers are tokens read with `int()`, not typed values.
- **Matching a schema scans every static fact for every partial match.** Nothing indexes `Static`, so grounding costs about
  partial matches times static facts; fine for thousands, not for millions.
- Everything the stateful planner could not do (one resource, an exhaustive search over worlds) still applies.

## Language review

This closes the first of the two recurring gaps. The second, an aggregate over matching facts, is untouched: grounding here
still builds each method with a `Partial` chain, one static pattern at a time, where a "for each match" conditional element
over a list would do it in one rule.
