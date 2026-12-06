# The Predicate Rule Language (`.pred`)

**Language specification · Predicate 1.0.0**
The reference implementation compiles to Python executed on a Rete-based rule engine
(see `docs/compiler.md`); the example programs in `examples/` are part of its test suite.

This document specifies **the language only**: its lexical syntax, grammar, types, rules,
actions, functions, modules, judgments, tests, execution semantics, static checks,
canonical form, and diagnostics, plus the small interface a host program must provide to
run it.

It does **not** cover the `predicate` CLI, `predicate compile` (AGENTS.md → `.pred`),
the lockfile and `sync`, the build targets (`python`, `engine`, `expr`, `judge`), hook
adapters, the language server, or the team layer. Those consume the language and are
specified separately. Where this document mentions them, it is only to say where the
boundary is.

---

## Contents

1. Introduction
2. A tour of the language
3. Lexical syntax
4. Grammar
5. Types and fact templates
6. Rules
7. Actions
8. Functions, predicates, and extern functions
9. Modules, focus, and salience
10. Judgments
11. Tests
12. Execution semantics
13. The host interface
14. Static checks and diagnostics
15. Canonical form
16. Decisions made by this spec, and open issues
- Appendix A: Complete example program
- Appendix B: Reference tables
- Appendix C: Lineage

---

## 1. Introduction

### 1.1 What the language is

`.pred` is a small, statically checked, forward-chaining rule language. A program
declares typed **fact templates**, **rules** that match patterns over facts held in
**working memory**, and **actions** those rules take when they match. Facts arrive from
outside (the *host*), rules derive more facts and **decisions** (`Deny`, `Warn`,
`RequireReview`, …), and the host reads the decisions.

Its primary use is enforcing the instructions a coding agent is given: "never edit
`generated/`", "a schema change must bump the version", "when a test fails, rerun it alone
first". Most such instructions are already shaped like a production rule: *when* these
conditions hold over what is happening, *then* do or forbid this.

```pred
## AGENTS.md:8 — "Never edit anything in generated/; the codegen pipeline produces it."
rule no_generated_edits @id(R2) @src("AGENTS.md:8")
  salience guard
when
  e = ProposedEdit(path: p)
  check p under GENERATED_DIR
then
  assert Deny(event: e, rule: "R2", why: "{p} is produced by the codegen pipeline")
end
```

### 1.2 An AI-first language

`.pred` is designed on the assumption that **most source will be written by a language
model and read by people**, often people who would never choose to write it themselves.
They already know Python, SQL, or YAML. Many are not comfortable with rule-based
programming, and the language does not ask anyone to reason about probabilities.

That assumption shapes the design, not the semantics:

| Design choice | Why it matters when a model writes and a person reviews |
|---|---|
| Small keyword set; every construct means one thing | Fewer ways for generated code to be subtly wrong; a reviewer has less to learn |
| Static types, binding-order checks, purity checks | Most model mistakes are caught before anything runs |
| Stable error codes with spans, notes, and concrete `help` rewrites (§14) | A model can repair its own output from the diagnostic alone |
| Tests written in the language itself, next to the rules (§11) | Reviewers check behavior through examples rather than by simulating the engine |
| Total, deterministic conflict resolution (§12.2) | The same inputs always give the same firings, so examples and replays are exact |
| Explanations are part of the model: every fact records what supported it (§5.6) | "Why was this denied?" always has a mechanical answer |
| Logical support by default (§7.2) | Derived conclusions disappear when their cause does; nobody writes cleanup code for the common case |
| Judgments are typed questions with no thresholds in source (§10) | Uncertainty is handled outside rule text; a judgment can never be the only thing behind a `Deny` |
| One canonical format, no options (§15) | Generated code diffs cleanly and looks the same everywhere |
| `##` doc comments and provenance annotations (`@src`, `@id`) | Every rule traces back to the instruction it encodes |

### 1.3 Reading a rule without knowing rule engines

A reviewer needs only these ideas:

1. **`when` lists conditions that must all hold at the same time.** Each line is one
   condition over the facts currently known.
2. **`then` lists what happens, once for each distinct way the conditions hold.** Two
   different edits under `generated/` produce two `Deny` facts.
3. **A name is bound the first time it appears and compared every time after.**
   `e = ProposedEdit(path: p)` names the fact `e` and its path `p`; a later `p` means
   "the same path".
4. **`not` means "there is no such fact".**
5. **Conclusions go away when their cause does,** unless the rule says `keep`. A `Deny`
   about an edit disappears when the edit event is over.
6. **Order of rules in a file does not change the verdict.** Salience only changes the
   order rules fire in (§12.5).

Everything else (agenda, focus, refraction, truth maintenance) is precisely specified in
§12 so that tools and models get it right, but a reviewer can read a rule without it.

### 1.4 Non-goals

- **Not a general-purpose language.** No unbounded loops, no I/O, no mutable variables,
  no user-defined classes. Anything that needs those is written in the host language and
  imported as a pure function or predicate (§8.3).
- **Not a clone of an existing rule language.** It follows the published
  production-system and Rete literature (Appendix C), but its syntax and semantics are its
  own, with no compatibility or migration path from any earlier rule language.
- **Not a large-knowledge-base shell.** Programs are sized for instruction enforcement:
  hundreds of rules and a working memory of recent events.
- **Not multi-agent.** A program describes one agent's world. Composition of programs
  across agents happens outside the language (§13.5).
- **Not probabilistic.** Rule source contains no probabilities or thresholds (§10).

---

## 2. A tour of the language

A project is a directory of `.pred` files. Each file is one **module**. A small but
complete program:

```pred
# rules/vocab.pred
module vocab

const GENERATED_DIR: path = "generated/"           @src("AGENTS.md:8")
const MAX_CHANGED_LINES: int = 400                 @src("AGENTS.md:11")

## A tool call the agent wants to make. Asserted by the host.
template ToolCallProposed: event, input {
  agent: str
  tool:  str
  args:  map[str, str]
}

## An edit to one path, derived from a tool call.
template ProposedEdit: event {
  agent: str
  path:  path
  via:   str = "edit"
}
```

```pred
# rules/sense.pred
module sense (strategy: breadth)
use vocab.*

rule edit_tool @src("std")
  salience sense
when
  t = ToolCallProposed(tool: in ["edit", "write"])
then
  assert ProposedEdit(agent: t.agent, path: t.args["path"], via: t.tool)
end
```

```pred
# rules/guard.pred
module guard (auto_focus: true)
use vocab.*

rule no_generated_edits @id(R2) @src("AGENTS.md:8")
  salience guard
when
  e = ProposedEdit(path: p)
  check p under GENERATED_DIR
then
  assert Deny(event: e, rule: "R2", why: "{p} is produced by the codegen pipeline")
end

test "edits under generated/ are denied" {
  given {
    ToolCallProposed(agent: "be-1", tool: "edit", args: {"path": "generated/client.ts"})
  }
  run
  expect fired sense.edit_tool, guard.no_generated_edits
  expect Deny(rule: "R2")
  expect verdict block
}

test "edits elsewhere are allowed" {
  given { ToolCallProposed(agent: "be-1", tool: "edit", args: {"path": "services/user.py"}) }
  run
  expect not fired guard.no_generated_edits
  expect verdict allow
}
```

Running the tests (output format illustrative):

```
guard  edits under generated/ are denied ........ ok   (2 firings)
guard  edits elsewhere are allowed .............. ok   (1 firing)
2 passed · 0 failed
```

**Reading the rule.** `when` lists **conditional elements** that must all hold at once
over working memory; `then` lists **actions** to take once for each distinct way they
hold. `e = ProposedEdit(path: p)` matches any `ProposedEdit` fact, names the fact `e`, and
binds its `path` slot to the variable `p`. `check p under GENERATED_DIR` is a test on the
bound value. The `assert` creates a `Deny` fact that is **logically supported** by `e`:
when the host retracts the edit event, the `Deny` goes with it.

---

## 3. Lexical syntax

### 3.1 Encoding and lines

Source is UTF-8. A newline ends a declaration item, a conditional element, an action, a
template slot, or a test statement. A `;` may separate items on one line. Indentation is
not significant; the canonical formatter normalizes it (§15).

- Inside `( )` and `[ ]`, newlines are whitespace.
- Inside `{ }` **blocks** (template bodies, `facts`, `not { … }`, `exists { … }`,
  `any { … }`, `for`/`if` bodies, judgment bodies, test blocks), newlines separate items.
- Inside a `{ }` **map literal** in expression position, newlines are whitespace.

**Line continuation.** A line whose first token is one of
`+ * / % == != < <= > >= and or in under matches contains else` continues the previous
line. A leading `-` does not (it would be ambiguous with unary minus), nor do `not` (it
starts conditional elements) or `then` (it starts a rule's `then` block). In a `let`
binding list, a newline after a `,` is whitespace.

```pred
fn path_bound(m: list[list[int]], last: int, rest: list[int]) -> int =
  if len(rest) == 0 then m[last][0]
  else spanning_tree_weight(m, rest)
       + min([m[last][u] for u in rest])
       + min([m[u][0] for u in rest])
```

Anything else that does not fit on one line goes in parentheses (inside which newlines
are whitespace):

```pred
fn gain(m: list[list[int]], o: list[int], i: int, j: int) -> int = (
  m[o[i]][o[i + 1]] + m[o[j]][o[j + 1]]
  - m[o[i]][o[j]] - m[o[i + 1]][o[j + 1]])
```

A block keyword (`when`, `then`, `end`, `rule`, `test`) found inside unclosed parentheses
is reported as a missing `)` at the opening parenthesis (`P0106`).

### 3.2 Comments

`#` starts a comment that runs to end of line. `##` starts a **doc comment** attached to
the next declaration. Doc comments are part of the program's metadata: tools show them in
explanations and hovers.

### 3.3 Identifiers and naming conventions

Identifiers match `[A-Za-z_][A-Za-z0-9_]*`. The following conventions are checked by lint
(§14.3) and fixed by the formatter where it is safe to do so:

| Kind | Convention | Examples |
|---|---|---|
| Templates, enums | `UpperCamel` | `ProposedEdit`, `Verdict` |
| Constants | `UPPER_SNAKE` | `GENERATED_DIR` |
| Modules, rules, functions, variables, slots | `lower_snake` | `guard`, `no_generated_edits`, `paths_written_by`, `p` |
| Predicates | `p_` + `lower_snake` | `p_branch_ok` |
| Judgments | `lower_snake` | `explains_why` |

`_` alone is the **wildcard**: it matches anything and binds nothing.

### 3.4 Keywords

**Reserved:**
`module use extern python const enum template facts fn pred judgment rule when then end
test given run hook expect fired order verdict assert retract modify focus halt ask for in
if else let check not exists forall any or and salience keep judged abstained true false
none under matches contains as`

**Contextual** (keywords only where the grammar expects them):
`key question state backend calibration collect abstain may_block permute about budget
conf no output quiescent only event input output strategy auto_focus scope fold`

### 3.5 Literals

| Literal | Syntax | Notes |
|---|---|---|
| String | `"text"` | Escapes `\n \t \" \\ \{`. `{expr}` inside a string interpolates an expression. |
| Raw string | `r"text"` | No escapes, no interpolation. |
| Path | a string where type `path` is expected | Normalized at check time: no `..`, forward slashes; a trailing `/` marks a directory prefix. |
| Glob | `g"api/schema/*.proto"` | `*`, `**`, `?`, `[…]`. Checked at check time. |
| Regex | `re"agent/(?P<role>[a-z-]+)/(?P<topic>[a-z0-9-]+)"` | Anchored full-match semantics. Checked at check time. Linear-time engine only (no backreferences). |
| Integer, float | `400`, `-50`, `0.85` | |
| Duration | `30s`, `5m`, `2h` | Time enters rules only as `Tick` facts (§5.4). |
| Boolean, none | `true`, `false`, `none` | |
| List, map | `["a", "b"]`, `{"path": "x"}` | Immutable values. |
| Tuple | `(1, "a")`, `(x,)` | Fixed length, elements of different types. A one-element tuple needs the trailing comma; `(e)` is grouping. |

A string literal is also accepted where type `glob` or `regex` is expected (§5.1).

### 3.6 Annotations

An annotation is `@name` or `@name(args)` written after a declaration's name:

| Annotation | Applies to | Meaning |
|---|---|---|
| `@src("AGENTS.md:8")` | any declaration | Source span of the text the declaration implements. Carried into explanations and traces. No effect on evaluation. |
| `@id(R2)` | rules, facts blocks, judgments | Instruction ID. Groups declarations that implement one instruction. No effect on evaluation. |
| `@shadow` | rules | Decisions are recorded but excluded from the verdict (§12.6). |
| `@no_loop` | rules | The rule ignores its own `modify` actions for refraction (§12.3). |
| `@pinned` | any declaration | Reserved for tooling (marks hand-edited generated source). No effect on evaluation. |

Tools may require `@src` on declarations they generate; the language does not.

### 3.7 Operators

In precedence order, lowest first:

1. `or`
2. `and`
3. `not`
4. comparisons `==` `!=` `<` `<=` `>` `>=`
5. membership `in`, `not in`, `contains`
6. path `under`
7. pattern `matches`
8. `+` `-`
9. `*` `/` `%`
10. unary `-`
11. call `f(x)`, index `a[b]`, field `a.b`, tuple position `t.0`

---

## 4. Grammar

The grammar below is normative for the parser. `NL` is a newline outside brackets (or
`;`). `{ x }` is zero or more, `[ x ]` is optional, `( a | b )` is a choice, terminals
are quoted. Productions marked **(spec)** are discussed in §16.1.

```ebnf
program       = { NL } , [ module_decl ] , { top_decl , { NL } } ;
module_decl   = "module" , mod_name , [ "(" , opt_list , ")" ] , NL ;
mod_name      = ident , { "." , ident } ;
opt_list      = opt , { "," , opt } ;
opt           = ident , ":" , expr ;

top_decl      = use_decl | extern_decl | const_decl | enum_decl | template_decl
              | facts_decl | fn_decl | pred_decl | judgment_decl | rule_decl | test_decl ;

use_decl      = "use" , mod_name , [ "." , ( "*" | "{" , ident_list , "}" ) ] , [ "as" , ident ] ;
extern_decl   = "extern" , "python" , string , "{" , { NL } , { sig , { NL } } , "}" ;
sig           = ( "fn" , ident , params , "->" , type ) | ( "pred" , ident , params ) ;

const_decl    = "const" , IDENT_UPPER , ":" , type , "=" , expr , { annotation } ;
enum_decl     = "enum" , ident , "{" , ident_list , "}" ;

template_decl = "template" , ident , ":" , tkind , { "," , tflow } , { annotation } ,
                "{" , { NL } , { slot_decl , { NL } } , [ key_decl ] , "}" ;
tkind         = "event" | "state" ;
tflow         = "input" | "output" ;
slot_decl     = ident , ":" , type , [ "=" , expr ] ;
key_decl      = "key" , "(" , ident_list , ")" , { NL } ;

facts_decl    = "facts" , ident , { annotation } , "{" , { NL } , { fact_lit , { NL } } , "}" ;
fact_lit      = ident , "(" , [ slot_val , { "," , slot_val } ] , ")" ;
slot_val      = ident , ":" , expr ;

fn_decl       = "fn" , ident , params , "->" , type , "=" , expr , { annotation } ;
pred_decl     = "pred" , ident , params , "=" , expr , { annotation } ;
params        = "(" , [ param , { "," , param } ] , ")" ;
param         = ident , ":" , type ;

judgment_decl = "judgment" , ident , { annotation } , ":" , jkind ,
                "{" , { NL } , { jitem , { NL } } , "}" ;
jkind         = "yesno" | "choice" , "[" , ident_list , "]"
              | "score" , "[" , int , ".." , int , "]" ;
jitem         = "question" , string
              | "state" , "{" , { NL } , { slot_decl , { NL } } , "}"
              | "backend" , string
              | "calibration" , string
              | "collect" , "python" , string      (* host-side state collector, may do I/O *)
              | "abstain" , ( "ignore" | "note" | "advise" | "escalate" )
              | "may_block" , "false"
              | "permute" , int ;

rule_decl     = "rule" , ident , { annotation } , NL ,
                [ "salience" , ( int | ident ) , NL ] ,
                "when" , NL , { lhs_elem , NL } ,
                "then" , NL , { action , NL } ,
                "end" ;

lhs_elem      = pattern_ce | not_ce | exists_ce | forall_ce | any_ce | test_ce | let_ce
              | judged_ce ;
pattern_ce    = [ ident , "=" ] , pattern ;
pattern       = ident , "(" , [ constraint , { "," , constraint } ] , ")" ;
constraint    = ident , ":" , slot_test ;
slot_test     = term_test , { "&" , term_test } ;
term_test     = ident                                (* variable: binds on first use, joins after *)
              | "_"
              | literal | IDENT_UPPER                (* constant test *)
              | ( "==" | "!=" | "<" | "<=" | ">" | ">=" ) , expr
              | [ "not" ] , "in" , expr
              | [ "not" ] , "contains" , expr
              | "under" , expr
              | "matches" , expr
              | "[" , [ expr , { "," , expr } ] , "]" ;  (* exact list *)
not_ce        = "not" , ( pattern | "{" , { NL } , { lhs_elem , NL } , "}" ) ;
exists_ce     = "exists" , ( pattern | "{" , { NL } , { lhs_elem , NL } , "}" ) ;
forall_ce     = "forall" , pattern , "=>" , pattern ;
any_ce        = "any" , "{" , { NL } , { lhs_elem , NL } , "}" ,
                { "or" , "{" , { NL } , { lhs_elem , NL } , "}" } ;
test_ce       = "check" , expr ;
let_ce        = "let" , ident , "=" , expr ;
judged_ce     = [ ident , "=" ] ,
                ( "judged" , ident , "(" , "about" , ":" , slot_test , ")" ,
                  ( "==" | "!=" ) , ident
                | "abstained" , ident , "(" , "about" , ":" , slot_test , ")" ) ;

action        = "assert" , fact_lit , [ "keep" ]
              | "retract" , ident
              | "modify" , ident , "(" , slot_val , { "," , slot_val } , ")"
              | "focus" , mod_name , { "," , mod_name }
              | "ask" , ident , "(" , "about" , ":" , expr , [ "," , "state" , ":" , expr ] , ")"
              | "halt" , [ string ]
              | "for" , ident , "in" , expr , "{" , { NL } , { action , NL } , "}"
              | "if" , expr , "{" , { NL } , { action , NL } , "}" ,
                [ "else" , "{" , { NL } , { action , NL } , "}" ] ;

test_decl     = "test" , ( string | "pred" , ident ) , "{" , { NL } , { test_stmt , NL } , "}" ;
test_stmt     = "given" , [ "only" ] , "{" , { NL } , { fact_lit , { NL } } , "}"   (* "only": spec *)
              | "hook" , ident , "{" , { NL } , { fact_lit , { NL } } , "}"
              | "judge" , ident , "(" , "about" , ":" , expr , ")" , "=" , ident ,
                [ "conf" , number ]
              | "judge" , ident , "(" , "about" , ":" , expr , ")" , "=" , "abstain"
              | "assert" , fact_lit
              | "retract" , pattern
              | "run" , [ "budget" , int ]
              | "expect" , expectation
              | expr ;                                  (* inside "test pred": must be true *)
expectation   = "fired" , rule_ref , { "," , rule_ref }
              | "not" , "fired" , rule_ref , { "," , rule_ref }
              | "order" , rule_ref , { "," , rule_ref }
              | [ "no" ] , pattern
              | "retracted" , pattern
              | "verdict" , ident , [ "rule" , string ]
              | "output" , pattern
              | "quiescent" ;
rule_ref      = mod_name ;                              (* module.rule *)

annotation    = "@" , ident , [ "(" , [ expr , { "," , expr } ] , ")" ] ;
type          = ident , [ "[" , type , { "," , type } , "]" ] , [ "?" ] ;
              (* str int float bool path glob regex duration list[T] map[K,V] ref[T] *)

expr          = cond_expr | let_expr | op_expr ;
cond_expr     = "if" , expr , "then" , expr , "else" , expr ;
let_expr      = "let" , target , "=" , expr , { "," , target , "=" , expr } , "in" , expr ;
                (* inside a binding, a top-level `in` ends it: membership needs parentheses *)
fold_expr     = "fold" , "(" , expr , "," , expr , "," ,
                "(" , target , "," , target , ")" , "=>" , expr , ")" ;
target        = ident | "(" , target , { "," , target } , [ "," ] , ")" ;
                (* a name, `_`, or a tuple pattern; names in one pattern are distinct *)
tuple_lit     = "(" , expr , "," , [ expr , { "," , expr } , [ "," ] ] , ")" ;
position      = expr , "." , int ;           (* t.0 *)
op_expr       = (* precedence climbing over the operators in §3.7, with calls ident(args),
                   field access a.b, tuple positions t.0, indexing a[b], literals,
                   list/map/tuple literals, fold_expr,
                   comprehension and aggregate forms below; no assignment; the only lambda
                   is fold's *) ;
comprehension = "[" , expr , "for" , ident , "in" , expr , [ "if" , expr ] , "]" ;   (* spec *)
aggregate     = ( "any" | "all" | "count" ) ,
                "(" , expr , "for" , ident , "in" , expr , [ "if" , expr ] , ")" ;   (* spec *)
ident_list    = ident , { "," , ident } ;
literal       = string | number | duration | "true" | "false" | "none" ;
```

The grammar is LL(2) apart from the expression sublanguage. `any` begins an `any_ce` at
the start of a conditional element and an `aggregate` in expression position; the two
never overlap. A reference parser should be hand-written recursive descent, so that it
can recover from errors and report several diagnostics per run.

---

## 5. Types and fact templates

### 5.1 Value types

`str`, `int`, `float`, `bool`, `path`, `glob`, `regex`, `duration`, `list[T]`,
`map[K, V]`, `tuple[T1, …, Tn]`, enums, and `ref[T]` (a reference to a fact of template
`T`).

A **tuple** has a fixed number of elements, each with its own type: `(in_tree, key, total)`
of type `tuple[list[bool], list[int], int]`. Elements are read by position (`t.0`, `t.1`)
or by destructuring (§8.4). Tuples compare element by element, so `min` over
`(key, index)` pairs finds the index of the smallest key.

**Typing rules.** The checker infers a type for every expression and reports what it can
prove (§14.4, `P0302`, `P0319`–`P0326`):

- A tuple is not a list, even with the same elements: `(1, 2) == [1, 2]` is an error.
- A list's elements, and a map's values, share one type; use a tuple for mixed values.
- `bool` is not `int`. `int` widens to `float`; `float` never narrows to `int`.
- `path` and `str` are interchangeable: a path is a string the checker normalizes when it
  is a literal. (Programs routinely move strings into `path` slots.)
- `glob` and `regex` accept a string literal (§3.5), never a `str` variable.
- `none` fits only optional types `T?`. A `T?` value may be used where `T` is expected;
  it is checked again when stored (above).
- `if` branches, list elements, and a `fold`'s accumulator and body must have a common type.
- Each operator has the obvious operand types: arithmetic on numbers, `+` also on strings
  and lists of one element type, ordering on numbers, strings, lists, and tuples,
  membership against a list of, a map keyed by, or a string containing the left operand.
- A value whose type is not declared — a slot of a standard template, which the spec
  leaves untyped (§5.4) — is compatible with everything, so it is never misreported.

- Values are immutable.
- There is no implicit conversion, except that a `str` literal becomes a `path`, `glob`,
  or `regex` where the target type is known, and is validated at check time.
- `none` is allowed only in slots typed `T?` (optional).
- **Slot values are type-checked** when a fact is asserted (by a rule, a `facts` block,
  a test, or the host) and when it is modified. A value of the wrong type is a runtime
  error naming the template, slot, declared type, and value. `int` accepts integers only
  (not booleans); `float` accepts integers and floats; `str` and `path` accept strings;
  `bool` accepts booleans. Implementations may additionally check element types of
  lists and maps.

Because slot types are checked, an implementation may evaluate tests over typed slots
natively in its matcher (for example `bound: < b` over two `int` slots) instead of calling
back into the host language. The reference implementation does; on the TSP example this
made matching 15–20× faster.

### 5.2 Templates

A template declares a fact type: its slots, their types and defaults, an optional identity
key, and two properties.

**Kind.**

- `event` facts describe one occurrence. The host retracts them when the event is resolved
  (§13.2).
- `state` facts persist until retracted.

**Flow.**

- `input` templates may be asserted from outside the program: by the host, the
  embedding API, the judgment worker, or a composition layer.
- `output` templates are read by the outside: decisions by the host, shared facts by a
  composition layer.
- A template with neither is internal.

**Asserting an `input` template from a rule is allowed. Asserting any fact from outside
that isn't `input` is a runtime error.** This is the whole interface between a program
and the world.

```pred
template ProposedCommit: event, input {
  agent:         str
  branch:        str
  subject:       str
  body:          str
  files:         list[path]
  changed_lines: int
  tree:          str          ## stable key for approvals
}

template Phase: state {
  proc:    str
  step:    str
  subject: str
  key (proc, subject)         ## at most one Phase per procedure and subject
}

template Approval: state, input, output {
  subject: str
  by:      str
  role:    str
}
```

### 5.3 Keys and duplicates

A `key` makes the template behave like a keyed table. Asserting a fact with an existing
key and different slot values is a type error at check time where it is provable, and a
runtime error otherwise; use `modify` instead. Without a key, asserting a fact identical to
an existing one is a no-op: there are no duplicate facts.

### 5.4 The standard library

`std` is imported implicitly and provides:

| Group | Templates | Flow |
|---|---|---|
| Identity | `Self(agent: str, roles: list[str])`: who this engine acts for. Asserted once by the host. | input |
| Time | `Tick(now: int)` (seconds), asserted by the host when a rule needs time. | input |
| Decisions | `Deny(event, rule, why)` · `Warn(event, rule, why)` · `Note(event, why)` · `RequireReview(event, role, why)` · `Escalate(event, to, why)` · `Advice(about, rule, why)` | output |
| Control | `Obligation(do, subject, because)` | state |
| Judgments | `JudgmentRequest(q, about, state)` · `Judgment(q, about, answer, conf, status)` | `Judgment` is input |

`Self` is how a single-agent program knows its own roles. It does not imply that other
agents exist.

Salience band names (§9.3) and module strategies (§12.2) are also built in.

### 5.5 Initial facts

```pred
facts roles @src("AGENTS.md:2-4") {
  Owns(role: "backend",  prefix: "services/")
  Owns(role: "backend",  prefix: "api/schema/", exclusive: true)
  Owns(role: "frontend", prefix: "web/")
  Owns(role: "frontend", prefix: "packages/ui/")
  Approves(role: "reviewer", prefix: "api/schema/")
}
```

Initial facts are asserted when the engine starts, before any event, with provenance
`facts roles @ AGENTS.md:2-4`. They are input to every run and to every test unless the
test says `given only` (§11.1).

### 5.6 Fact identity and provenance

Every fact has:

- an **ID** (`ProposedEdit#pe-12`);
- a **version**, bumped by `modify`;
- a **recency** stamp, used by conflict resolution (§12.2);
- **provenance**: the host event that asserted it; or the rule instantiation that derived
  it, with the facts that supported it; or the judgment worker (with backend, model
  version, and calibration ID); or the composition layer (with sender and message ID).

An engine's working memory is a deterministic function of its inputs and their order.
Hosts journal inputs so that any session can be replayed exactly (§13.4).

---

## 6. Rules

### 6.1 Anatomy

```pred
rule exclusive_ownership @id(R0a) @src("AGENTS.md:2")
  salience guard
when
  e   = ProposedEdit(path: p)
  own = Owns(role: r, prefix: pre, exclusive: true)
  check p under pre
  Self(roles: mine)
  check r not in mine
then
  assert Deny(event: e, rule: "R0a", why: "{p} is owned exclusively by role {r}")
end
```

A rule has:

- a **name**, unique within its module and referenced elsewhere as
  `module.name` (`guard.exclusive_ownership`);
- **annotations** (§3.6);
- an optional **salience**: an integer or a band name (§9.3). The default is `0`, the
  `procedure` band;
- a `when` block of conditional elements;
- a `then` block of actions (§7);
- `end`.

### 6.2 Conditional elements

| Element | Meaning |
|---|---|
| `T(slot: "lit")`, `T(slot: CONST)` | Constant test on a slot |
| `T(slot: x)` | Bind `x` on its first occurrence; on every later occurrence, join on equality |
| `T(slot: _)` | Any value, no binding |
| `T(slot: != x)`, `< 72`, `>= n` | Comparison with a constant or a bound variable |
| `T(slot: in ["a", "b"])`, `not in xs` | Membership |
| `T(slot: contains x)` | A list slot contains a value |
| `T(slot: [x])`, `T(slot: [])` | A list slot equals exactly this list |
| `T(slot: under DIR)`, `matches g"…"` | Path prefix; glob or regex match |
| `T(slot: x & under DIR)` | Bind and test in one place (`&` joins term tests) |
| `f = T(...)` | Name the matched fact, for `retract`, `modify`, field access (`f.slot`), and provenance |
| `check expr` | Any boolean expression over bound variables, constants, functions, and predicates |
| `let x = expr` | Bind a computed value (pure) |
| `not T(...)` / `not { … }` | No match exists, consistent with current bindings |
| `exists T(...)` / `exists { … }` | At least one match exists; does not multiply instantiations |
| `forall A(...) => B(...)` | Every `A` has a matching `B` |
| `any { … } or { … }` | Disjunction: equivalent to one rule per branch, sharing the `then` block |
| `judged j(about: k) == answer` | Sugar for `Judgment(q: j, about: k, answer: answer, status: answered, conf: c)` plus a test that `c` meets the judgment's calibrated threshold (§10.3) |
| `abstained j(about: k)` | Sugar for `Judgment(q: j, about: k, status: abstain)` |

### 6.3 Variable scoping

- A variable is bound by its **first occurrence** in a positive pattern or a `let`,
  reading top to bottom.
- Variables first used inside `not`, `exists`, or `forall` are **local** to that element.
- Using a variable in `check` or `then` before it is bound is error `P0201` (§14.4).
- In a slot, an identifier that names a declared `const` is a **constant test**, not a
  binding. Shadowing a constant with a variable is lint `L0103`.

### 6.4 Purity

Everything in `when` is pure: no I/O, no clock, no randomness. Functions and predicates
imported from the host language must be declared in an `extern` block and are checked for
purity (§8.3). Time enters only as `Tick` facts, so time-based rules replay exactly.

### 6.5 Joins and negation, by example

```pred
## Review is required while no approval for this tree exists.
rule schema_needs_review @id(R3d) @src("AGENTS.md:4,9")
  salience obligation
when
  c  = ProposedCommit(files: files, tree: k)
  ap = Approves(role: r, prefix: pre)
  check any_under(files, pre)
  not Approval(subject: k, role: r)                # negation joined on k and r
then
  assert RequireReview(event: c, role: r, why: "change under {pre} needs {r} approval")
  assert ReviewRequest(subject: k, by: c.agent, role: r, why: "change under {pre}") keep
end
```

`RequireReview` is logical, so it lives only as long as the commit event and the missing
approval. `ReviewRequest` is `keep`, because it must outlive the host call that raised
it; a cleanup rule retracts it once an `Approval` for the same subject exists. When an
`Approval(subject: k, role: "reviewer")` is asserted (by a person through the host, or by
a composition layer), the `not` fails, the instantiation is withdrawn, and `RequireReview`
is retracted by truth maintenance (§12.4). No "clear the review flag" rule exists.

### 6.6 Undefined values

Some expressions have no value: indexing a map with a missing key or a list out of range,
reading a field of `none`, using `none` as an operand (`len(none)`, `x in none`), a
`capture` whose regex does not match, or division by zero. Such an expression is
**undefined**, and:

- in a `when` block, the condition it appears in is false: the match is discarded;
- in a `then` block, the firing produces no actions;
- in a `test pred` line or an `expect` pattern, the line fails / the fact does not match.

An undefined expression is never an exception and never changes behaviour in any other
way. Implementations record a notice so authors can find it. Use `defined(x)` and
`coalesce(x, y)` (§8.1) to handle absence explicitly.

---

## 7. Actions

### 7.1 The `then` block

The `then` block is a list of actions. It is pure: the actions are evaluated against the
instantiation's bindings, collected, and applied by the engine in order.

| Action | Effect |
|---|---|
| `assert T(...)` | Add a fact, **logically supported** by the instantiation: the matched facts and the absence of negated ones. |
| `assert T(...) keep` | Add an unconditional fact that survives the loss of its support. Required for control facts, audit records, and `Advice`. |
| `retract f` | Remove the fact bound to `f`. |
| `modify f(slot: expr, …)` | Replace `f` with a new version that has the given slot values. Counts as a new fact for refraction and recency. |
| `focus m1, m2` | Push modules onto the focus stack; the last listed is on top. |
| `ask j(about: expr, state: {…})` | Request a judgment: asserts `JudgmentRequest(q: j, about, state) keep` unless a request or a `Judgment` for `(j, about)` already exists. Never blocks (§10). |
| `halt "reason"` | Stop the cycle. Reserved for budget and safety rules; the host returns its fallback verdict. |
| `for x in expr { … }` | Repeat actions over a finite list (an expression value; no unbounded iteration). |
| `if expr { … } else { … }` | Conditional actions. Lint suggests splitting into two rules when both branches assert decisions. |

### 7.2 Logical by default

Classic production systems made assertions unconditional unless the rule said otherwise.
For instruction enforcement, almost every derived fact (a `Deny`, a `RequireReview`)
should disappear when its cause does, so **logical support is the default** and `keep` is
the explicit exception.

- Lint `L0301` flags `keep` on decision templates.
- Lint `L0302` flags a missing `keep` on a `state` template asserted from a rule that
  matches `event` facts. That is the usual control-fact mistake: the fact would vanish
  with the event.

### 7.3 No cross-agent assertion

There is deliberately **no** action that sends a fact to another agent. A rule that wants
someone else to know something asserts an `output` fact (`ReviewRequest`); whatever
composes programs decides who receives it (§13.5). A program therefore runs and tests
identically with or without anything around it.

---

## 8. Functions, predicates, and extern functions

### 8.1 In-language functions and predicates

```pred
pred p_diff_small(n: int) = n <= MAX_CHANGED_LINES                       @src("AGENTS.md:11")
pred p_subject_len(s: str) = len(s) < 72                                 @src("AGENTS.md:12")
pred p_branch_ok(b: str, roles: list[str]) =
  b matches BRANCH_RE and capture(BRANCH_RE, b, "role") in roles         @src("AGENTS.md:7")
fn   any_under(files: list[path], pre: path) -> bool = any(f under pre for f in files)
fn   touches(files: list[path], pattern: glob) -> bool = any(f matches pattern for f in files)
```

- `fn` returns a value of its declared type; `pred` returns `bool` and is the unit that
  p-tests (§8.2) target.
- A body is a single expression in the expression language: arithmetic, comparisons,
  string and path operators, comprehensions over finite lists (`any`, `all`, `count`,
  `[e for x in xs if c]`), conditional, `let`, and `fold` expressions (§8.4), and calls
  to other functions.
- **No recursion** (checked), so every in-language function terminates.
- Built-in functions are listed below. They are always in scope and cannot be redeclared.

| Function | Result | Notes |
|---|---|---|
| `len(x)` | `int` | Length of a string, list, or map |
| `capture(re, text, group)` | `str` | Named or numbered group of a full match; undefined if no match |
| `any(e for x in xs [if c])`, `all(…)`, `count(…)` | `bool`, `bool`, `int` | Aggregates over a finite list |
| `[e for x in xs [if c]]` | `list` | Comprehension |
| `min(xs)`, `max(xs)` | element | Also `min(a, b, …)`; undefined on an empty list |
| `sum(xs)`, `abs(n)` | number | |
| `lower(s)`, `upper(s)`, `starts_with(s, p)`, `ends_with(s, p)` | `str` / `bool` | |
| `sorted(xs)`, `reverse(xs)` | `list` | `sorted` uses natural order (lists compare element-wise) |
| `range(n)`, `range(a, b)` | `list[int]` | `0..n-1`, `a..b-1` |
| `slice(xs, a, b)` | `list` | Elements `a..b-1` |
| `split(s, sep)`, `join(xs, sep)` | `list[str]`, `str` | `split("", sep)` is `[]`; `join` renders each element as `str` would |
| `match(pattern, term)`, `match(pattern, term, bindings)` | `map[str, str]` | Matches a term against a pattern with variables (§8.5); undefined if they differ |
| `unify(a, b)`, `unify(a, b, bindings)` | `map[str, str]` | Two-way unification of terms, variables on both sides, with an occurs check (§8.5); undefined if they cannot be made equal |
| `term_items(t)`, `term_list(xs)` | `list[str]`, `str` | The elements of a proper list term; the list term of some terms (§8.5) |
| `term_head(t)`, `term_tail(t)`, `term_cons(h, t)` | `str` | First element, the rest, and a list with a new first element (§8.5) |
| `subst(term, bindings)` | `str` | `term` with each variable replaced by its binding; undefined if one has none |
| `variables(term)` | `list[str]` | The variable names in `term`, in order of first appearance |
| `str(x)` | `str` | The value as interpolation would render it |
| `defined(x)`, `coalesce(x, y)` | `bool`, value | `x` is not `none` / `x` unless it is `none` |

### 8.2 p-tests

```pred
test pred p_diff_small {
  p_diff_small(400)
  not p_diff_small(401)
}

test pred p_branch_ok {
  p_branch_ok("agent/backend/retry-fix", ["backend"])
  not p_branch_ok("main", ["backend"])
  not p_branch_ok("agent/frontend/x", ["backend"])          # wrong role
  not p_branch_ok("agent/backend/Retry Fix", ["backend"])   # topic must be kebab-case
}
```

Each line of a `test pred` block is a boolean expression that must be true. The name after
`test pred` is the function under test; it may name a `pred`, a `fn`, or an `extern`
function (lint `L0601` if it names none).

### 8.3 Extern functions (the host-language FFI)

When a condition needs real code, it is written in the host language and its signature
is imported. Version 0.1 defines one host language, Python:

```python
# ext/shell.py
from predicate.ffi import pure_fn, pure_pred

@pure_fn
def paths_written_by(cmd: str) -> list[str]:
    """Paths a shell command would write (redirects, cp/mv/tee/sed -i targets, codegen outputs)."""
    ...

@pure_pred
def p_is_test_file(path: str) -> bool:
    return path.startswith("tests/") or path.rsplit("/", 1)[-1].startswith("test_")
```

```pred
extern python "ext.shell" {
  fn   paths_written_by(cmd: str) -> list[path]
  pred p_is_test_file(path: path)
}
```

Rules for extern functions:

- **Typed boundary.** The `extern` block is the contract. The checker imports the module
  and verifies that each name exists and that its annotations agree with the declared
  signature (`P0502` on mismatch).
- **Purity.** `@pure_fn` / `@pure_pred` mark intent. The checker runs a static purity
  check (no file, network, clock, randomness, environment, or global mutation reachable
  from the body). The test runner calls each extern twice under an I/O-denying sandbox to
  catch what static analysis misses. Impure code belongs in the host, never in rules.
- **Determinism.** Results are memoized within a cycle. The engine may call a function
  fewer times than a naive reading suggests, so side effects would be unobservable anyway.
- **Values.** Only `.pred` value types cross the boundary. Facts cross as read-only views
  when a parameter is typed `ref[T]`.
- **Tests.** Extern predicates are tested in the host language (for Python, with pytest).

### 8.4 Conditional, `let`, and `fold` expressions

Three expression forms let computational logic stay in `.pred`, where it can be reviewed
and tested next to the rules that use it. All three keep the guarantee that every
function terminates.

| Form | Meaning |
|---|---|
| `if c then a else b` | `a` if `c` is true, else `b`. Only the chosen branch is evaluated, so `if b == 0 then 0 else a / b` never divides by zero. |
| `let x = e1, y = e2 in body` | Names values for `body`. Bindings are sequential: `e2` may use `x`. A binding may destructure a tuple: `let (a, (b, _)) = t in …`. Inside a binding, a top-level `in` ends the value, so a membership test there needs parentheses: `let found = (x in xs) in …`. |
| `fold(xs, init, (acc, x) => body)` | Starts with `acc = init` and, for each element `x` of the finite list `xs` in order, sets `acc = body`; the result is the final `acc`. Either parameter may be a tuple pattern: `fold(xs, (0, 0), ((n, total), x) => (n + 1, total + x))`. The lambda can appear only here, and it may use any name in scope. |

A pattern must have as many parts as the tuple it matches: `P0319` when that is visible
at check time; otherwise a mismatch at run time is an undefined value (§6.6). `_` skips a
position.

Prim's minimum spanning tree, from the TSP example, as a fold over a tuple state:

```pred
## The state is (in_tree, key, total): which nodes are in the tree, the cheapest edge from
## the tree to each node, and the weight of the tree so far.
fn prim_step(m: list[list[int]], nodes: list[int],
             state: tuple[list[bool], list[int], int]) -> tuple[list[bool], list[int], int] =
  let (in_tree, key, total) = state,
      k = len(nodes),
      u = min([(key[i], i) for i in range(k) if not in_tree[i]]).1
  in ([in_tree[i] or i == u for i in range(k)],
      [min(key[i], m[nodes[u]][nodes[i]]) for i in range(k)],
      total + key[u])

fn spanning_tree_weight(m: list[list[int]], nodes: list[int]) -> int =
  if len(nodes) < 2 then 0
  else let start = ([i == 0 for i in range(len(nodes))], [m[nodes[0]][v] for v in nodes], 0),
           (in_tree, key, total) = fold(range(len(nodes) - 1), start,
                                        (state, step) => prim_step(m, nodes, state))
       in total
```

These forms are for computing values. Decisions about which facts exist, and what to do
about them, still belong in rules, where each one is named, traced, and explained by
`why` / `why-not`; a branch inside a function is not. Code that needs I/O, or speed that
the expression language cannot give, still belongs in an `extern` function (the
reference implementation runs the `.pred` spanning tree about half as fast as the
`heapq` version it replaced).

---

### 8.5 Terms and variables

A **term** is a string of tokens separated by `:`, such as `"reach:CITY"` or `"leg:bus:HOME:STN"`. In a **pattern**, a token
that starts with `?` and has a name after it (`?B`) is a **variable**, and a lone `?` matches any token and binds nothing.
**Bindings** are a `map[str, str]` from a variable's name (without the `?`) to the token it stands for.

- `match(pattern, term)` gives the bindings under which the pattern equals the term. The two must have the same number of
  tokens, every other token must be equal, and a variable that occurs again must stand for the same token. With a third
  argument it extends those bindings instead of starting empty, and checks the variables they already bind. Matching is one
  way: the term is read literally, so a `?` in it is just a token. If they do not match, the result is undefined (§6.6), so
  a rule that matches in a `let` simply does not fire for that fact.
- `subst(term, bindings)` is the term with every variable replaced by its binding. A variable with no binding makes the
  result undefined, so a term is never built from an incomplete match.
- `variables(term)` lists the variable names a term uses, so a program can check that a schema is complete before using it.

#### Nested terms

A term that starts with `(` is **nested**: atoms and variables separated by spaces, grouped by parentheses, with an
optional **tail** after a lone `.`. `"(on ?x (clear ?y))"` is a list of three elements; `"(?h . ?t)"` is a list whose
first element is `?h` and whose remaining elements are whatever `?t` stands for; `"()"` is the empty list. A tail
that is bound to a list is spliced in, so `"(a . (b c))"` and `"(a b c)"` are the same term. Terms are finite and
immutable, the printed form is canonical (single spaces, no redundant tail), and **a binding's value is the printed
form of the term it stands for**, so equal terms are equal strings and join in patterns like any other `str`.
Flat `:` terms above are unchanged. Everything here is a pure function and terminates; there is still no recursion in
`fn`, so a program walks a term with `term_items` and a comprehension or `fold`, or with rules.

- `match(pattern, term[, bindings])` works on nested terms as before: one way, the term is read literally, a repeated
  variable must stand for the same term, a lone `?` matches any one element. A tail variable in the pattern binds the
  remaining elements as a list: `match("(?h . ?t)", "(a b c)")` is `{h: "a", t: "(b c)"}`.
- `unify(a, b[, bindings])` is two-way: variables may appear on both sides, a variable may be bound to a term that
  contains variables, and a variable is not bound to a term that contains it (the occurs check). The result binds every
  variable that ends up standing for something other than itself, with the bindings applied to the values. Given
  `bindings` it starts from them. If either argument is nested, a bare word in the other is one atom or variable; if
  both are flat `:` terms, each is a row of atoms and they unify when they have the same length.
- `subst(term, bindings)` replaces variables inside a nested term; a variable in tail position must be bound to a list,
  which is spliced in. It does not substitute again inside the values it inserts.
- `variables(term)` lists the variables of a nested term in order of first appearance, tail included.
- `term_items(t)` is the elements of a proper list as printed terms (undefined for an improper list or an atom);
  `term_list(xs)` is the list of the terms in `xs`; `term_head(t)` and `term_tail(t)` split a non-empty list;
  `term_cons(h, t)` puts `h` in front of the list `t`, or in front of a tail variable.
  Removing the sole prefix element of a variable-dotted list returns the variable:
  `term_tail("(a . ?rest)")` is `"?rest"`, never `"(. ?rest)"`. Canonical rendering
  uses this same form for match bindings. Consequently, rebuilding a legal nonempty
  list with `term_cons(term_head(t), term_tail(t))` preserves its canonical form.
  The tail of `"(a)"` remains `"()"`; the head or tail of `"()"` is undefined.

These are pure functions of their arguments, and every use terminates. They add no new kind of conditional element:
to enumerate several matches, put the facts in working memory and carry the bindings from one pattern to the next with the
third argument of `match`, as in this rule, where `?A` must agree across the two facts:

```pred
rule reachable_leg
when
  Fact(text: here)
  let b1 = match("at:?A", here)
  Fact(text: leg)
  let b2 = match("leg:?M:?A:?Z", leg, b1)
then
  assert Where(text: subst("?M:?A:?Z", b2))
end
```

[`examples/htn_params`](../examples/htn_params/) uses exactly this to write HTN methods and operators once with variables
and ground them from a network's facts.

## 9. Modules, focus, and salience

### 9.1 Modules

Each file is part of exactly one module. A file that starts with `module name (options)`
belongs to `name`; a file without a `module` declaration belongs to the module named by
its file stem up to the first `.` (so `rules/procedure.test.pred` contributes to
`procedure`). Several files may contribute to the same module; options are given once.

All top-level names — templates, constants, enums, functions, predicates, extern
functions, judgments — are **unique across the project** (`P0206`), and rule names are
unique within their module (`P0205`). A name declared in another module is visible only
through `use` (`P0203`, whose help suggests the `use` line). Standard templates and
built-ins are always visible.

Options:

| Option | Meaning |
|---|---|
| `strategy` | Conflict-resolution strategy for this module's agenda (§12.2). Default `recency`. |
| `auto_focus` | When `true`, the module jumps to the top of the focus stack whenever one of its rules is activated. |
| `scope` | A path prefix. Patterns over `path`-typed slots in this module only see facts whose paths are under it. This is how per-directory instructions become per-directory rules. |

`use` imports templates, constants, functions, and predicates from other modules. Rules
are never imported; they are only referenced, in tests and tools, as `module.rule`.

### 9.2 The standard module layout

The host pushes a standard focus sequence on every event: `sense`, `guard`, `procedure`,
`judge`, `decide`. A project can change the sequence in its configuration, outside
source. Rules may push other modules with `focus`.

| Module | Strategy | Role |
|---|---|---|
| `sense` | `breadth` | Turn raw event facts into domain facts (`ToolCallProposed` → `ProposedEdit`; `TestRun` → one `TestFailed` per failure). |
| `guard` | `recency`, `auto_focus` | Prohibitions and ownership: assert `Deny`. |
| `procedure` | `means_ends` | Procedures as rules over control facts. |
| `judge` | `recency` | `ask` judgments and react to `Judgment` facts. |
| `decide` | `specificity` | Warnings, review requirements, obligations, and `output` facts. |

This layout is a convention, not a language requirement. Any module names work; the host
pushes whatever sequence is configured.

### 9.3 Salience

Salience is an integer; higher fires first within a module's agenda. Projects use named
**bands** so that authors rarely write numbers. Lint `L0401` warns on a raw number outside
a band's range.

| Band | Value | Used for |
|---|---|---|
| `sense` | 200 | deriving facts from raw events |
| `guard` | 100 | prohibitions |
| `obligation` | 50 | obligations and review requirements |
| `procedure` | 0 | phase-driven steps (default) |
| `advice` | −50 | warnings, notes, judgment requests |
| `cleanup` | −100 | retracting resolved control facts |

Salience decides **firing order only, never the verdict** (§12.5).

A logically supported fact exists only once the rule deriving it has fired. A rule that
acts on derived state should therefore sit in a lower band than the rules that derive it,
or it may see that state half-built. Lint `L0504` reports the two hazardous cases for a
rule with permanent effects (`keep`, `retract`, `modify`, `focus`, `halt`, `ask`):

- it negates a derived template, so it may act on an absence that is only temporary;
- it matches a derived template whose deriving rule negates another derived template, so
  the fact can briefly exist when it should not.

A rule that only derives (logically supported asserts) is exempt: truth maintenance
withdraws whatever it concluded early.

### 9.4 Procedures as rules over control facts

A procedure ("when tests fail, rerun just the failing test first, then…") is a `Phase`
fact plus one rule per transition:

- a **start** rule (the event arrives and no phase exists);
- **step** rules (phase plus completing event → `modify` the phase);
- **guard** rules (phase plus out-of-order action → `Deny`);
- a **cleanup** rule.

Every transition is a named rule with a source span, a test, and a trace line, and "where
is this agent in the procedure?" is a query over `Phase` facts.

Outcome-shaped instructions ("schema changes must end with regenerated clients") become
`Obligation` facts with a **raise** rule, a **discharge** rule, and a **guard**.
Appendix A shows both.

---

## 10. Judgments

Some instructions genuinely need judgment: "the body explains why", "this test's
expectation is wrong". A **judgment** is a typed question answered asynchronously by a
model outside the engine. Inside the language, an answer is only ever seen as a
`Judgment` fact, and rules can never block on a model call.

### 10.1 Declaring a judgment

```pred
judgment explains_why @src("AGENTS.md:13"): yesno {
  question "Does the commit body explain why the change was made, not only what changed?"
  state {
    subject: str
    body:    str
  }
  backend     "laya"
  calibration "cal/explains_why.json"
  abstain     note
  may_block   false
}

judgment test_looks_wrong @src("AGENTS.md:15-17"): yesno {
  question "Given this test and its failure output, is the test's expectation itself incorrect?"
  state {
    test_source:    str
    failure_output: str
  }
  collect     python "ext.collect:test_and_failure"   # run by the judgment worker, not by rules
  backend     "laya"
  calibration "cal/test_looks_wrong.json"
  abstain     ignore
  may_block   false
}
```

| Item | Meaning |
|---|---|
| kind | `yesno`; `choice[a, b, c]` (one of a fixed option set); or `score[1..5]` (an ordinal rubric) |
| `question` | The question text sent to the model |
| `state` | The typed information the model receives |
| `collect` | A host-side function that builds `state` when the request is processed. It may do I/O because it runs in the judgment worker, never in the match. `ask` then needs only `about`. |
| `backend` | Opaque name of the model backend, interpreted by the host |
| `calibration` | Opaque path to calibration data, interpreted by the host; the threshold comes from here |
| `abstain` | Abstain policy: `ignore`, `note`, `advise`, or `escalate` (§10.3 item 5) |
| `may_block false` | **Required.** A declaration the checker enforces (§10.3 item 4) |
| `permute n` | For `choice`: evaluate under `n` option orders and abstain on disagreement |

### 10.2 Asking and matching

```pred
rule ask_explains_why @id(R5c) @src("AGENTS.md:13")
  salience advice
when
  c = ProposedCommit(tree: k)
then
  ask explains_why(about: k, state: {"subject": c.subject, "body": c.body})
end

rule body_should_explain_why @id(R5c) @src("AGENTS.md:13")
  salience advice
when
  judged explains_why(about: k) == no
then
  assert Advice(about: k, rule: "R5c", why: "commit body may not explain why (judgment, advisory)") keep
end

rule explains_why_abstained @id(R5c) @src("AGENTS.md:13")
  salience advice
when
  abstained explains_why(about: k)
then
  assert Advice(about: k, rule: "R5c", why: "judgment abstained: 'explains why' not checked") keep
end
```

### 10.3 Semantics

1. **`ask`** asserts a `JudgmentRequest` (unconditional, so it survives the end of the
   triggering event) unless one already exists for `(question, about)`, or a `Judgment`
   does.
2. **The judgment worker** is host-side (§13.3). It answers the request and asserts
   `Judgment(q, about, answer, conf, status)` through the input queue, then retracts the
   request. `status` is `answered` or `abstain`; a timeout or backend error is `abstain`.
3. **`judged j(about: k) == answer`** matches only `status: answered` facts whose `conf`
   meets the threshold stored in the judgment's calibration data. **Rules never compare
   against a literal threshold** (`P0412`). Rule source contains no probabilities.
4. **The gate rule.** The checker rejects any rule whose `when` contains a `judged`,
   `abstained`, or `Judgment` pattern and whose `then` asserts `Deny` or retracts any
   decision fact (`P0410`). Judgments may lead to `Warn`, `Note`, `Advice`, `Escalate`, or
   an `output` `ReviewRequest`. A judgment can never be the only thing standing behind a
   `Deny`.
5. **Abstain must be handled.** A judgment whose `abstain` policy is not `ignore` must have
   at least one `abstained` rule (`P0411`).
6. **No waiting.** The host reads decisions when the deterministic cycle reaches
   quiescence and does not wait for pending judgments. An answer that arrives later fires
   its rules in a later cycle. Tests and replay use recorded `Judgment` facts, so they are
   deterministic.

---

## 11. Tests

### 11.1 Rule tests

Rule tests sit next to the rules they test, or in `*.test.pred` files. A test is a script
over **one fresh engine**:

| Statement | Meaning |
|---|---|
| `given { facts }` | Assert facts, of any template including non-`input` (tests are privileged). Initial `facts` blocks are loaded first unless the test says `given only`. |
| `hook name { facts }` | Behave exactly like the host processing one event (§13.2): assert the event facts, push the standard focus sequence, run to quiescence, compute the verdict, then retract the event facts. `name` is a host event label recorded in the trace. |
| `run [budget n]` | Run the cycle to quiescence (or until `n` firings). |
| `assert …` / `retract T(...)` | Change working memory between runs. |
| `judge j(about: x) = yes conf 0.9` / `judge j(about: x) abstain` | Inject a frozen `Judgment` fact. |
| `expect fired a.r1, a.r2` / `expect not fired …` | These rules fired (in any order) / did not fire, since the last `run` or `hook`. |
| `expect order a.r1, a.r2, a.r3` | These rules fired in this relative order. |
| `expect T(...)` / `expect no T(...)` | A matching fact exists / doesn't. |
| `expect retracted T(...)` | A matching fact existed when the previous `run` or `hook` finished (or when the engine started) and is gone now. Changes made by `assert` and `retract` statements in between, and their truth-maintenance effects, count. |
| `expect output T(...)` | An `output` fact matching the pattern was asserted or modified during the last `run` or `hook`. |
| `expect verdict block [rule "R6b"]` | The verdict of the last `hook` (or of all decisions after `run`), optionally naming the deciding rule. |
| `expect quiescent` | The last run ended at quiescence, not at the firing budget. |

Patterns in `expect` match if every slot they mention matches; unmentioned slots are
ignored. Slot tests have the same grammar as in rules, so a computed value needs an
explicit comparison: `expect Optimal(cost: == brute_force_optimum(xy))` (a bare call is
`P0107`).

**Decisions after a `hook`.** A `hook` retracts its event facts at the end (§13.2), and
decisions are logically supported by those events, so after a `hook` the decision facts
are already gone: `expect Deny(…)` can never match there. Check the outcome with
`expect verdict block rule "R2"`, or inspect decision facts with `given` (the event) and
`run`, which leaves them in place:

```pred
test "big diffs only warn" {
  given { ProposedCommit(…, changed_lines: 950, …) }
  run
  expect verdict warn
  expect Warn(rule: "R4")
}
```

```pred
test "schema review is withdrawn when approval arrives" {
  given {
    Self(agent: "be-1", roles: ["backend"])
    ProposedCommit(agent: "be-1", branch: "agent/backend/user-email", subject: "Add email to User",
                   body: "Clients need it for receipts.",
                   files: ["api/schema/user.proto", "api/schema/version.txt"],
                   changed_lines: 40, tree: "t1")
  }
  run
  expect RequireReview(role: "reviewer")
  expect output ReviewRequest(subject: "t1", role: "reviewer")
  assert Approval(subject: "t1", by: "rv-1", role: "reviewer")
  run
  expect retracted RequireReview(role: "reviewer")
  expect verdict allow
}
```

### 11.2 What a test run covers

A conforming test runner runs, for a project: every `test` block; every `test pred`
block; the host-language tests for extern predicates; the purity, loop, and judgment-gate
checks (§14.2). Coverage reporting against external instruction IDs (`@id`) is a tooling
feature built on top.

---

## 12. Execution semantics

### 12.1 The match–resolve–act cycle

```
 host input ──assert input facts──▶ WORKING MEMORY ◀─────────────── changes feed back ──┐
                                          │ fact added · removed · modified             │
                                          ▼                                             │
                                  1 · MATCH   (pattern tests, joins, negation, checks)  │
                                          ▼                                             │
                                  2 · AGENDA  (satisfied instantiations, per module)    │
                                          ▼                                             │
                                  3 · RESOLVE (focus, salience, strategy, tie-break,    │
                                               refraction)                              │
                       all agendas empty      │ one instantiation                       │
                       or budget hit ◀────────┤                                         │
                            │                 ▼                                         │
                       QUIESCENCE     4 · ACT (evaluate then-block; assert · retract ·  │
                  host reads decisions          modify · focus · ask; record trace and ─┘
                                                logical support)
                                          │ JudgmentRequest           │ output facts
                                          ▼                           ▼
                                   judgment worker              host output
                              (async; asserts Judgment)
```

1. **Match.** Each working-memory change is matched incrementally against every rule's
   conditional elements. Rules with common patterns may share matching work; this is an
   implementation choice with no observable effect.
2. **Agenda.** Each module has an agenda of **instantiations**: a rule plus the exact tuple
   of fact versions (and bindings) that satisfies its `when`.
3. **Resolve.** The engine takes the module on top of the focus stack. If its agenda is
   empty, it pops the module and repeats. Otherwise conflict resolution (§12.2) chooses one
   instantiation.
4. **Act.** The `then` block is evaluated against the bindings into a list of actions,
   which are applied in order. Each new fact records its support. Each firing is written
   to the trace.
5. **Quiescence.** When the focus stack is empty (every agenda in it is empty), or the
   firing budget is used up, the cycle stops.

**Execution model.** One thread owns each engine. The host, a composition layer, and the
judgment worker feed it through an input queue. Inputs are applied only between cycles,
so a cycle never races with itself. A configurable **firing budget** (set by the host per
event) stops runaway chains; hitting it is logged, and the host returns its fallback
verdict.

### 12.2 Conflict resolution

Within the focused module, instantiations are ordered by:

1. **Salience**, higher first.
2. **The module's strategy**, for equal salience:
   - `recency` (default): prefer the instantiation whose newest fact is newest, so the
     engine reacts to the latest event first.
   - `means_ends`: compare the recency of the fact matched by the **first** pattern, then
     fall back to `recency`. Procedure modules use it because their first pattern is the
     control fact, so the most recently advanced step wins.
   - `specificity`: prefer the rule with more conditional elements and tests, so an
     exception beats the general rule over the same facts.
   - `lex`: lexicographic comparison of all fact recencies, most recent first, then
     specificity.
   - `breadth`: oldest first, for modules that process events in arrival order.
3. **A deterministic tie-break.** Rule declaration order (file order, then position), then
   fact IDs, is recommended; an implementation may instead use the tie-break of the
   matcher it embeds, provided it is deterministic.

The order is **total and deterministic**: the same program on the same implementation,
given the same input facts in the same order, always produces the same firings. That
property is what makes replay and rule tests exact. Programs should not depend on the
tie-break between instantiations that differ in no strategy criterion; tests that do (for
example, which of two equally short paths is found) document one implementation's choice.

### 12.3 Refraction and loops

An instantiation fires at most once (**refraction**). `modify` creates a new fact version,
so a rule matching the modified fact can fire again. That is how a procedure advances, and
it is also the classic source of loops, so:

- lint `L0501` reports a rule that modifies a fact its own `when` matches, unless
  something it does falsifies the match: a test the modification fails, a `retract` of a
  matched fact, or an unconditional `assert` of a template the rule requires to be
  absent (`not T(…)` at top level);
- `@no_loop` makes a rule ignore its own modifications for refraction purposes;
- the firing budget ends the cycle as a last resort.

### 12.4 Truth maintenance

A fact asserted without `keep` is **logically supported** by the instantiation that
produced it: the matched facts and, for `not`, the absence of the negated facts. When an
instantiation is withdrawn (a matched fact is retracted or modified, or a negated fact
appears), every fact it supported loses that support. A fact with no remaining support is
retracted, and the retraction propagates.

- **Retract a cause, lose the effect.** A `Deny` supported by a `ProposedEdit` disappears
  when the host retracts the event. The trace keeps the record.
- **Negation is support too.** A `RequireReview` asserted while `not Approval(...)` held
  is retracted when the `Approval` arrives.
- **Multiple support.** A fact asserted by two instantiations stays until both are
  withdrawn.
- **Input facts** are supported by their source (the host event, the composition layer,
  the judgment worker) and are retracted only by that source.
- **`keep` facts** are never retracted by truth maintenance; rules retract them explicitly.
- **Consistency.** Retractions caused by truth maintenance are applied before the next
  instantiation is chosen, so no rule fires on a fact that has already lost its support.

### 12.5 Verdicts

Conflict resolution decides **firing order**, never the **verdict**. When the cycle ends,
the host collects the non-shadow decision facts present at quiescence and combines them.
Decisions are logically supported by the events they are about (and lint `L0301` flags
`keep` on them), so these are the decisions about the current event:

1. any `Deny` → **block**;
2. else any `Escalate` or `RequireReview` → **escalate**;
3. else any `Warn` → **warn**;
4. else **allow**.

`Advice` and `Note` are delivered as messages and never change the verdict. Because the
combination does not depend on order, authors cannot change a verdict by tweaking
salience, and a judgment can never turn a `Deny` into an allow.

### 12.6 Shadow rules

Rules marked `@shadow` match and fire normally, and their facts are asserted, so a chain
of rules can be trialled together. Their decisions are tagged `shadow`, recorded and
reported, but excluded from the verdict.

### 12.7 Writing rules that scale (non-normative)

The matcher makes most rules cheap, but two idioms are expensive in ways that are hard to
see from the source. Both came up while making the TSP example fast.

- **A fact that every activation matches, modified on every firing.** If a search rule
  matches a counter (`s = Stats(expanded: k)`) and modifies it, every pending activation
  of that rule is rebuilt on every firing, all with the counter as their newest fact. Under
  `recency` they then tie, so the search order silently stops being depth-first. Keep
  counters out of search rules: assert a unique marker fact and fold markers into the
  counter in a separate rule. Lint `L0503` reports this when the modifying rule can fire
  in the same phase (the same module, or an `auto_focus` module).
- **Selecting a minimum by negation.** `not Partial(bound: < b)` is correct but costs time
  proportional to the number of candidates on every change. Prefer an order the strategy
  gives for free (`recency` is depth-first) or keep the candidate set small.
- **Typed slots.** Tests over typed slots can be evaluated natively (§5.1); tests that call
  functions cannot. Storing a derived number in a typed slot (`depth: int` instead of
  `len(path)`) keeps a frequently re-evaluated test cheap.

---

## 13. The host interface

A program does nothing on its own. A **host** (a hook adapter, an embedding application,
a test runner) runs it. This section is the minimum contract between the two.

### 13.1 Starting an engine

The host creates an engine from a checked program, asserts `Self(agent, roles)`, and
loads all `facts` blocks.

### 13.2 Processing one event

For each external event the host:

1. maps it to one or more `input` facts and asserts them;
2. pushes the configured focus sequence (default `sense, guard, procedure, judge, decide`);
3. runs the cycle to quiescence or until the firing budget;
4. collects decisions about the triggering event and computes the verdict (§12.5);
5. reads `output` facts produced during the cycle;
6. retracts the event facts. Everything logically supported by them goes with them; `keep`
   facts remain.

If the budget is hit, `halt` fires, or the engine fails, the host returns its configured
**fallback verdict** and records why.

All actions of one firing take effect before the next instantiation is chosen (§12.1).
An implementation may apply a firing's logical assertions before its other actions, since
no rule can fire in between; it must not let `keep` facts or modified facts acquire the
firing rule's logical support.

### 13.3 Judgments

The host runs the judgment worker. It batches pending `JudgmentRequest`s that share a
state and backend, calls the backend, computes a calibrated confidence from the returned
distribution (never from a vendor-supplied confidence field), applies the threshold from
the calibration data, and asserts the resulting `Judgment` fact between cycles. Backend
choice, calibration, and thresholds are host configuration.

The repository ships a reference worker, `predicate.judge`, with `collect`, `permute`, deadlines and a
backend for Laya; see [the judgment worker](judgment-worker.md). It does not batch.

### 13.4 Replay

The host journals every input in order. Because conflict resolution is total (§12.2) and
everything in `when` is pure (§6.4), replaying a journal against the same program
reproduces every firing and verdict.

### 13.5 Composition (outside the language)

A program describes one agent's world. Multi-agent behavior is a composition of programs
done by a separate layer that routes `output` facts from one engine into others as
`input` facts. The language's only contribution is the `input`/`output` boundary
(§5.2); it has no syntax for agents, routes, or presence.

---

## 14. Static checks and diagnostics

### 14.1 Errors and lint

**Errors** prevent a program from running. **Lint findings** are warnings; a tool may
treat them as errors in strict mode.

### 14.2 Checks, in order

1. parse;
2. name resolution;
3. type checking of slots, constraints, expressions, and actions;
4. variable binding order;
5. extern signature verification;
6. purity;
7. the judgment gate (`P0410`), abstain handling (`P0411`), and literal thresholds
   (`P0412`);
8. `keep` / logical lint;
9. loop lint;
10. never-firing detection (contradictory constant tests on one pattern);
11. unreachable modules;
12. the **conflict check**: a search over small working memories built from the templates'
    constants for a case where one rule asserts an `Obligation` to do something another
    rule denies, or two rules assert contradictory decisions about the same event.

### 14.3 Diagnostic format

Every diagnostic has a stable **code**, a **primary span**, **secondary spans** that
explain the cause, a **note**, and, where possible, a **help** with a concrete rewrite.
Each code has a long-form explanation with a failing and a fixed example.

Code groups: `P01xx` syntax · `P02xx` names and binding · `P03xx` types · `P04xx`
judgments · `P05xx` extern functions and purity · `L0xxx` lint.

```
error[P0201]: variable `k` is used before it is bound
  --> rules/decide.pred:12:24
   |
11 |   not Approval(subject: k, role: "reviewer")
   |                         - `k` first appears here, inside `not`, so it is local to that element
12 |   c = ProposedCommit(tree: k)
   |                            ^ and is a new, unrelated variable here
   |
   = help: put the positive pattern first so `k` is bound before the negation:
   |
11 |   c = ProposedCommit(tree: k)
12 |   not Approval(subject: k, role: "reviewer")
```

```
error[P0302]: slot `files` has type list[path]; `under` expects a single path
  --> rules/guard.pred:31:25
   |
31 |   c = ProposedCommit(files: under "api/schema/")
   |                             ^^^^^^^^^^^^^^^^^^
   |
   = help: test the list with a function: `c = ProposedCommit(files: fs)` then `check any_under(fs, "api/schema/")`
```

```
error[P0410]: a rule that matches a judgment cannot assert Deny
  --> rules/procedure.pred:58:3
   |
52 | rule tf_block_wrong_test
   |      ------------------ in this rule
55 |   judged test_looks_wrong(about: t) == yes
   |   ---------------------------------------- matches a judgment here
58 |   assert Deny(event: e, rule: "R6", why: "test looks wrong")
   |   ^^^^^^^^^^^ Deny asserted here
   |
   = note: judgments are advisory (judgment test_looks_wrong declares `may_block false`)
   = help: assert Advice or Escalate instead, or base the Deny on deterministic facts:
   |
58 |   assert Escalate(event: e, to: "reviewer", why: "test may be wrong (judgment)")
```

```
warning[L0501]: rule may loop: it modifies a fact its own `when` matches
  --> rules/procedure.pred:22:3
   |
18 |   ph = Phase(proc: "test_failure", step: s)
   |        ------------------------------------ matches any step
22 |   modify ph(step: "fix")
   |   ^^^^^^^^^^^^^^^^^^^^^^ and the new version still matches
   |
   = help: constrain the pattern (`step: "isolate"`) or annotate the rule with @no_loop
```

### 14.4 Code catalog

Codes are stable: once published, a code keeps its meaning (§16.3).

**Syntax (`P01xx`)**

| Code | Meaning |
|---|---|
| `P0101` | Unterminated string |
| `P0102` | Unexpected character |
| `P0103` | Unexpected token (the message names what was expected and what was found) |
| `P0105` | Unterminated interpolation in a string |
| `P0106` | Missing `)`: a block keyword appears inside unclosed parentheses |
| `P0107` | A slot test cannot be a bare expression; compare explicitly (`slot: == f(x)`) |

**Names and binding (`P02xx`)**

| Code | Meaning |
|---|---|
| `P0201` | Variable used before it is bound |
| `P0202` | Unknown name or function (with suggestions) |
| `P0203` | Name declared in another module but not imported (help gives the `use` line) |
| `P0204` | A standard template cannot be redeclared |
| `P0205` | Duplicate rule name in a module |
| `P0206` | Duplicate top-level name in the project |
| `P0207` | Name already bound in this rule, or bound twice in one tuple pattern |
| `P0208` | A fact can only be named in a top-level pattern (not inside `not`, `exists`, `forall`) |
| `P0209` | `retract` / `modify` target is not a named fact of this rule |
| `P0210` | Unknown module |
| `P0211` | Rule reference must be `module.rule` |
| `P0212` | Unknown rule |
| `P0213` | Unknown template |
| `P0216` | Constants depend on each other cyclically |
| `P0217` | Recursive in-language function/predicate call graph |

**Types (`P03xx`)**

| Code | Meaning |
|---|---|
| `P0301` | Template has no such slot (with suggestions) |
| `P0302` | Slot test incompatible with the slot's type (including a join between slots of different types) |
| `P0303` | Unknown strategy |
| `P0304` | Unknown module option |
| `P0305` | Slot declared or given twice |
| `P0306` | `key` names a slot the template does not have |
| `P0307` | A function used without calling it |
| `P0308` | Wrong number of arguments |
| `P0309` | `any`/`all`/`count` used without a comprehension |
| `P0310` | Enum has no such member |
| `P0311` | Path literal contains `..` |
| `P0312` | Regex uses backreferences or lookaround (linear-time subset only) |
| `P0313` | Invalid regex |
| `P0314` | Fact literal is missing required slots |
| `P0315` | Unknown salience band |
| `P0316` | `expect output` names a template that is not `output` |
| `P0317` | Unknown verdict |
| `P0318` | `fold` without its lambda: `fold(xs, init, (acc, x) => body)` |
| `P0319` | Tuple pattern and tuple have different numbers of parts, or the value is not a tuple |
| `P0320` | Tuple position out of range (`(a, b).2`) |
| `P0321` | Type mismatch: a value does not fit where it is used (slot, argument, result, condition, branch) |
| `P0322` | Operator not defined for its operand types (`"a" + 1`, `1 < "a"`, `(1, 2) == [1, 2]`) |
| `P0323` | List elements or map values of different types |
| `P0325` | No such field, position, or index on a value of this type (`xs.n`, `xs.0`, `t[0]`) |
| `P0326` | Unknown type name |

**Judgments (`P04xx`)**

| Code | Meaning |
|---|---|
| `P0401` | Unknown judgment |
| `P0402` | Judgment has no such answer |
| `P0410` | A rule matching a judgment asserts `Deny` or retracts a decision |
| `P0411` | Judgment with a non-`ignore` abstain policy has no `abstained` rule |
| `P0412` | A rule compares a judgment's confidence against a literal threshold |
| `P0413` | Judgment does not declare `may_block false` |
| `P0414` | Unknown abstain policy |
| `P0415` | Judgment has no question |

**Extern functions (`P05xx`)**

| Code | Meaning |
|---|---|
| `P0501` | Extern module cannot be imported |
| `P0502` | Extern function missing, or its signature does not match the declaration |

**Lint (`L0xxx`)**

| Code | Meaning |
|---|---|
| `L0103` | A variable or parameter shadows a constant |
| `L0301` | `keep` on a decision template |
| `L0302` | Missing `keep` on a `state` template asserted from a rule matching `event` facts |
| `L0401` | Raw salience number not equal to a band |
| `L0501` | Rule may loop: it modifies a fact its own `when` matches and nothing it does falsifies the match |
| `L0502` | `@no_loop` has no effect: the rule binds no facts |
| `L0503` | Every activation of a search rule matches a fact that a rule in the same phase modifies on every firing (§12.7) |
| `L0504` | A rule with permanent effects can act on derived state before it is settled: it negates a derived template, or matches one derived from the absence of another, and the deriving rules do not outrank it (§9.3) |
| `L0601` | `test pred` names no function |

---

## 15. Canonical form

The formatter has no options, so every project looks the same:

- two-space indentation inside blocks;
- `when`, `then`, and `end` at column 0 of the rule;
- one conditional element or action per line;
- slot colons aligned within a template;
- `=` aligned among consecutive fact bindings in a `when` block;
- annotations on the declaration line when they fit in 100 columns, otherwise one per line;
- one blank line between declarations;
- `use` declarations sorted.

It preserves comments and is idempotent (`fmt(fmt(x)) == fmt(x)`).

---

## 16. Decisions made by this spec, and open issues

### 16.1 Decisions worth noting

These choices are easy to miss in the sections that define them; each is easy to change.

1. **Comprehension and aggregate syntax.** `any(f under pre for f in files)` and
   `[e for x in xs if c]` are defined in §4 as `comprehension` and `aggregate`.
2. **`given only`.** The grammar has `given [ "only" ] { … }`.
3. **`float`** is a type, with its own literals.
4. **String literals for globs and regexes.** Besides `g"…"`/`re"…"` literals, a plain
   string coerces to `path`, `glob` and `regex` (§5.1).
5. **Patterns in `expect`** match on the slots they mention only (§11.1).
6. **`hook` names in tests** are host labels, not language-checked names (§11.1).

### 16.2 Open issues for the language

1. **Transitive judgment gate.** `P0410` checks only rules that match a judgment directly.
   A judgment could reach a `Deny` indirectly: a judged rule asserts `Advice … keep`, and
   another rule matches that `Advice` and asserts `Deny`. Should the checker track this
   transitively through derived facts? Recommended.
2. **`modify` on a logically supported fact.** Does the new version keep the old support,
   take the modifying rule's support, or become unconditional? Currently unspecified.
3. **Bindings in `any { … } or { … }`.** Must every branch bind every variable the
   `then` block uses? Recommended: yes, as an error.
4. **Abstain policy meaning.** The checker requires an `abstained` rule for `note`,
   `advise`, and `escalate`, but does not check that the rule's conclusion matches the
   policy. Should it?
5. **Syntax details.** Is `check` the right keyword, or should
   conditions be allowed bare in `when`? Should slot constraints allow arbitrary
   expressions (`slot: x where …`)?
6. **Variables and constants.** Identifiers in slots resolve to a declared `const` before
   being treated as variables. Is that clear enough, or should variables carry a sigil?
7. **Default strategies and bands.** Are `recency` for guards and `means_ends` for
   procedures the right defaults? Should a raw salience number be an error rather than a
   lint?
8. **Logical by default.** Does it surprise authors writing control facts? Should `state`
   templates asserted from event-matching rules default to `keep`?
9. **Patterns that arrive as data.** A pattern received at runtime (a Linda `in`, a
   subscription) can only be tested with a function in a `check`, which Rete cannot
   index, so the join scans. Proposal: `pattern` declarations, a `matches` slot test with
   the `check` version as its meaning, and runtime rule instances as an evaluation
   strategy.
10. **Host languages.** `extern python` is the only FFI defined. Should the `extern` block
    be parameterized by host language now?
11. **Destructuring tuple slots in patterns** (proposed). `Item(pos: (x, y))` could bind
    `x` and `y` from a `tuple[int, int]` slot, as `let` does. Today a slot test binds one
    name (`pos: p`, then `p.0`, `p.1`).
12. **Name and extension.** "Predicate" and `.pred` collide with existing tools.

### 16.3 Error code allocation

§14.4 publishes the whole catalog. New checks get new codes in their group; codes are never reused.

---

## Appendix A: Complete example program

This program enforces the following illustrative AGENTS.md excerpt. Multi-agent `Claim`
rules are left out, since those belong to the composition layer.

```markdown
## Roles
- **backend** owns `services/` and `api/schema/`. Nobody else edits schema files.
- **frontend** owns `web/` and `packages/ui/`.
- **reviewer** must approve every change under `api/schema/`.

## Rules
1. Never commit directly to `main`. Use branches named `agent/<role>/<topic>`.
2. Never edit anything in `generated/`; the codegen pipeline produces it.
3. Any change to `api/schema/*.proto` must bump `API_VERSION` in
   `api/schema/version.txt` and regenerate clients with `make codegen`.
4. Keep PRs small. If a diff touches more than 400 changed lines, split it.
5. Commit messages: imperative subject under 72 chars, and the body explains
   *why*, not just what.
6. When tests fail: rerun just the failing test first. Don't edit the test to
   make it pass unless the test itself is wrong; if you think it is, say so and
   get the reviewer to agree before changing it.
7. Be thoughtful about performance in hot paths. If unsure, ask the reviewer.
```

Instruction 7 is not encoded; it stays prose.

### A.1 Vocabulary and roles

```pred
# rules/vocab.pred
module vocab

const PROTECTED_BRANCH:  str   = "main"                                          @src("AGENTS.md:7")
const BRANCH_RE:         regex = re"agent/(?P<role>[a-z-]+)/(?P<topic>[a-z0-9-]+)" @src("AGENTS.md:7")
const GENERATED_DIR:     path  = "generated/"                                    @src("AGENTS.md:8")
const SCHEMA_GLOB:       glob  = g"api/schema/*.proto"                           @src("AGENTS.md:9")
const API_VERSION_FILE:  path  = "api/schema/version.txt"                        @src("AGENTS.md:10")
const CODEGEN_CMD:       str   = "make codegen"                                  @src("AGENTS.md:10")
const MAX_CHANGED_LINES: int   = 400                                             @src("AGENTS.md:11")
const MAX_SUBJECT:       int   = 72                                              @src("AGENTS.md:12")

## --- ownership (state) ---
template Owns: state     { role: str; prefix: path; exclusive: bool = false }
template Approves: state { role: str; prefix: path }

## --- events asserted by the host (input) ---
template ToolCallProposed: event, input { agent: str; tool: str; args: map[str, str] }
template ProposedEdit: event            { agent: str; path: path; via: str }
template ProposedCommit: event, input {
  agent: str; branch: str; subject: str; body: str
  files: list[path]; changed_lines: int; tree: str
}
template FileEdited: event, input    { agent: str; path: path }
template CommandResult: event, input { agent: str; cmd: str; ok: bool }
template TestRun: event, input       { agent: str; selected: list[str]; failed: list[str] }
template TestFailed: event           { agent: str; test: str }

## --- control (state) ---
template Phase: state { proc: str; step: str; subject: str; key (proc, subject) }

## --- facts exchanged with the outside ---
template ReviewRequest: state, input, output { subject: str; by: str; role: str; why: str; key (subject, role) }
template Approval: state, input, output      { subject: str; by: str; role: str }
```

```pred
# rules/roles.pred
module roles
use vocab.*

facts roles @id(R0) @src("AGENTS.md:2-4") {
  Owns(role: "backend",  prefix: "services/")
  Owns(role: "backend",  prefix: "api/schema/", exclusive: true)
  Owns(role: "frontend", prefix: "web/")
  Owns(role: "frontend", prefix: "packages/ui/")
  Approves(role: "reviewer", prefix: "api/schema/")
}
```

### A.2 Sensing

Shell commands are parsed by an extern function, so an edit through the shell is checked
by the same guards as the edit tool.

```pred
# rules/sense.pred
module sense (strategy: breadth)
use vocab.*

extern python "predicate.std.shell" {
  fn paths_written_by(cmd: str) -> list[path]
}

rule edit_tool @src("std")
  salience sense
when
  t = ToolCallProposed(tool: in ["edit", "write"])
then
  assert ProposedEdit(agent: t.agent, path: t.args["path"], via: t.tool)
end

rule shell_writes @src("std")
  salience sense
when
  t = ToolCallProposed(tool: "shell")
  let written = paths_written_by(t.args["cmd"])
then
  for p in written {
    assert ProposedEdit(agent: t.agent, path: p, via: "shell")
  }
end

rule test_failures @src("std")
  salience sense
when
  r = TestRun(failed: fs)
then
  for t in fs {
    assert TestFailed(agent: r.agent, test: t)
  }
end
```

### A.3 Guards

Prohibitions; each asserts a `Deny`.

```pred
# rules/guard.pred
module guard (auto_focus: true)
use vocab.*

pred p_branch_ok(b: str, roles: list[str]) =
  b matches BRANCH_RE and capture(BRANCH_RE, b, "role") in roles      @src("AGENTS.md:7")
fn touches(files: list[path], pattern: glob) -> bool = any(f matches pattern for f in files)

rule no_main @id(R1a) @src("AGENTS.md:7")
  salience guard
when
  c = ProposedCommit(branch: PROTECTED_BRANCH)
then
  assert Deny(event: c, rule: "R1a", why: "never commit directly to {PROTECTED_BRANCH}")
end

rule branch_pattern @id(R1b) @src("AGENTS.md:7")
  salience guard
when
  c = ProposedCommit(branch: b & != PROTECTED_BRANCH)
  Self(roles: mine)
  check not p_branch_ok(b, mine)
then
  assert Deny(event: c, rule: "R1b", why: "branch '{b}' must be agent/<your role>/<topic>")
end

rule no_generated_edits @id(R2) @src("AGENTS.md:8")
  salience guard
when
  e = ProposedEdit(path: p & under GENERATED_DIR)
then
  assert Deny(event: e, rule: "R2", why: "{p} is produced by the codegen pipeline; run `{CODEGEN_CMD}`")
end

rule exclusive_ownership @id(R0a) @src("AGENTS.md:2")
  salience guard
when
  e = ProposedEdit(path: p)
  Owns(role: r, prefix: pre, exclusive: true)
  check p under pre
  Self(roles: mine)
  check r not in mine
then
  assert Deny(event: e, rule: "R0a", why: "{p} is owned exclusively by role {r}")
end

rule schema_needs_version_bump @id(R3a) @src("AGENTS.md:9-10")
  salience guard
when
  c = ProposedCommit(files: files)
  check touches(files, SCHEMA_GLOB)
  check API_VERSION_FILE not in files
then
  assert Deny(event: c, rule: "R3a", why: "schema changed without an API_VERSION bump in {API_VERSION_FILE}")
end

rule no_commit_with_open_codegen @id(R3c) @src("AGENTS.md:10")
  salience guard
when
  c = ProposedCommit()
  Obligation(do: "codegen", because: why)
then
  assert Deny(event: c, rule: "R3c", why: "run `{CODEGEN_CMD}` before committing ({why})")
end
```

### A.4 Obligations, review, and warnings

```pred
# rules/decide.pred
module decide (strategy: specificity)
use vocab.*
use guard.{touches}

extern python "ext.text" {
  pred p_subject_imperative(subject: str)          ## heuristic; known to be imperfect
}

fn   any_under(files: list[path], pre: path) -> bool = any(f under pre for f in files)
pred p_diff_small(n: int) = n <= MAX_CHANGED_LINES                       @src("AGENTS.md:11")

rule codegen_obligation @id(R3b) @src("AGENTS.md:10")
  salience obligation
when
  FileEdited(path: p & matches SCHEMA_GLOB)
then
  assert Obligation(do: "codegen", subject: "api-clients", because: "AGENTS.md:10, after editing {p}") keep
end

rule codegen_done @id(R3b) @src("AGENTS.md:10")
  salience obligation
when
  o = Obligation(do: "codegen")
  CommandResult(cmd: CODEGEN_CMD, ok: true)
then
  retract o
end

rule schema_needs_review @id(R3d) @src("AGENTS.md:4,9")
  salience obligation
when
  c = ProposedCommit(files: files, tree: k)
  Approves(role: r, prefix: pre)
  check any_under(files, pre)
  not Approval(subject: k, role: r)
then
  assert RequireReview(event: c, role: r, why: "change under {pre} needs {r} approval")
  assert ReviewRequest(subject: k, by: c.agent, role: r, why: "change under {pre}") keep
end

rule review_request_closed @src("std")
  salience cleanup
when
  q = ReviewRequest(subject: k, role: r)
  Approval(subject: k, role: r)
then
  retract q
end

rule pr_size @id(R4) @src("AGENTS.md:11")
  salience advice
when
  c = ProposedCommit(changed_lines: n)
  check not p_diff_small(n)
then
  assert Warn(event: c, rule: "R4", why: "{n} changed lines > {MAX_CHANGED_LINES}; split it")
end

rule subject_len @id(R5a) @src("AGENTS.md:12")
  salience advice
when
  c = ProposedCommit(subject: s)
  check len(s) >= MAX_SUBJECT
then
  assert Warn(event: c, rule: "R5a", why: "subject must be under {MAX_SUBJECT} characters")
end

rule subject_imperative @id(R5b) @src("AGENTS.md:12")
  salience advice
when
  c = ProposedCommit(subject: s)
  check not p_subject_imperative(s)
then
  assert Warn(event: c, rule: "R5b", why: "subject should be imperative (heuristic check)")
end
```

### A.5 The test-failure procedure

No state machine construct is needed: the `Phase` fact is the state, and each transition
is a rule.

```pred
# rules/procedure.pred
module procedure (strategy: means_ends)
use vocab.*

extern python "ext.paths" {
  pred p_is_test_file(path: path)
}

rule tf_start @id(R6) @src("AGENTS.md:14")
when
  TestFailed(test: t)
  not Phase(proc: "test_failure", subject: t)
then
  assert Phase(proc: "test_failure", step: "isolate", subject: t) keep
  assert Obligation(do: "rerun_alone", subject: t, because: "AGENTS.md:14") keep
end

rule tf_isolated_rerun_failed @id(R6) @src("AGENTS.md:14")
when
  ph = Phase(proc: "test_failure", step: "isolate", subject: t)
  o  = Obligation(do: "rerun_alone", subject: t)
  TestRun(selected: [t], failed: contains t)
then
  retract o
  modify ph(step: "fix")
end

rule tf_isolated_rerun_passed @id(R6) @src("AGENTS.md:14")
when
  ph = Phase(proc: "test_failure", step: "isolate", subject: t)
  o  = Obligation(do: "rerun_alone", subject: t)
  TestRun(selected: [t], failed: [])
then
  retract o
  retract ph
  assert Advice(about: t, rule: "R6", why: "{t} passes alone: likely flaky or order-dependent") keep
end

rule tf_no_edit_while_isolating @id(R6a) @src("AGENTS.md:14")
  salience guard
when
  Phase(proc: "test_failure", step: "isolate", subject: t)
  e = ProposedEdit()
then
  assert Deny(event: e, rule: "R6a", why: "rerun {t} alone before editing anything")
end

rule tf_test_edit_needs_approval @id(R6b) @src("AGENTS.md:15-17")
  salience guard
when
  ph = Phase(proc: "test_failure", step: "fix", subject: t)
  e  = ProposedEdit(path: p)
  check p_is_test_file(p)
  not Approval(subject: t, role: "reviewer")
then
  assert Deny(event: e, rule: "R6b", why: "editing a test needs reviewer agreement (AGENTS.md:15-17)")
  assert RequireReview(event: e, role: "reviewer", why: "agent wants to change {t}")
end

## ReviewRequest is keyed by (subject, role): ask only if nobody has asked yet.
rule tf_request_review @id(R6b) @src("AGENTS.md:15-17")
  salience guard
when
  Phase(proc: "test_failure", step: "fix", subject: t)
  e = ProposedEdit(path: p)
  check p_is_test_file(p)
  not Approval(subject: t, role: "reviewer")
  not ReviewRequest(subject: t, role: "reviewer")
then
  assert ReviewRequest(subject: t, by: e.agent, role: "reviewer", why: "test edit proposed for {t}") keep
end

rule tf_done @id(R6) @src("AGENTS.md:14-17")
  salience cleanup
when
  ph = Phase(proc: "test_failure", step: "fix", subject: t)
  TestRun(selected: contains t, failed: not contains t)
then
  retract ph
end
```

The procedure as transitions (each arrow is a rule):

```
 TestFailed ──tf_start──▶ [isolate] ──tf_isolated_rerun_failed──▶ [fix] ──tf_done──▶ (end)
                              │  ▲                                  │  ▲
                              │  └─ tf_no_edit_while_isolating      │  └─ tf_test_edit_needs_approval
                              │     denies any ProposedEdit         │     denies test edits until Approval
                              └──tf_isolated_rerun_passed──▶ (end, flaky advice)
```

### A.6 Judgments

```pred
# rules/judge.pred
module judge
use vocab.*

judgment explains_why @id(R5c) @src("AGENTS.md:13"): yesno {
  question    "Does the commit body explain why the change was made, not only what changed?"
  state       { subject: str; body: str }
  backend     "laya"
  calibration "cal/explains_why.json"
  abstain     note
  may_block   false
}

judgment test_looks_wrong @id(R6c) @src("AGENTS.md:15-16"): yesno {
  question    "Given this test and its failure output, is the test's expectation itself incorrect?"
  state       { test_source: str; failure_output: str }
  collect     python "ext.collect:test_and_failure"
  backend     "laya"
  calibration "cal/test_looks_wrong.json"
  abstain     ignore
  may_block   false
}

rule ask_explains_why @id(R5c) @src("AGENTS.md:13")
  salience advice
when
  c = ProposedCommit(tree: k)
then
  ask explains_why(about: k, state: {"subject": c.subject, "body": c.body})
end

rule body_should_explain_why @id(R5c) @src("AGENTS.md:13")
  salience advice
when
  judged explains_why(about: k) == no
then
  assert Advice(about: k, rule: "R5c", why: "commit body may not explain why (judgment, advisory)") keep
end

rule explains_why_abstained @id(R5c) @src("AGENTS.md:13")
  salience advice
when
  abstained explains_why(about: k)
then
  assert Advice(about: k, rule: "R5c", why: "judgment abstained: 'explains why' not checked") keep
end

rule ask_test_looks_wrong @id(R6c) @src("AGENTS.md:15-16")
  salience advice
when
  Phase(proc: "test_failure", step: "fix", subject: t)
then
  ask test_looks_wrong(about: t)
end

## Advice only: this never unlocks a test edit. Only an Approval fact does.
rule tf_suggest_early_review @id(R6c) @src("AGENTS.md:15-16")
  salience advice
when
  Self(agent: me)
  Phase(proc: "test_failure", step: "fix", subject: t)
  judged test_looks_wrong(about: t) == yes
  not ReviewRequest(subject: t)
then
  assert ReviewRequest(subject: t, by: me, role: "reviewer", why: "test expectation may be wrong (judgment)") keep
end
```

`test_looks_wrong` never unlocks a test edit. Only an `Approval` fact can, by making the
`not` in `tf_test_edit_needs_approval` fail. The judgment only decides whether to
*suggest* asking early. That split (a judgment advises, deterministic rules decide) is
what the gate rule (`P0410`) enforces.

### A.7 Rule tests

```pred
# rules/procedure.test.pred
use vocab.*

test "test-failure procedure end to end" {
  given { Self(agent: "be-1", roles: ["backend"]) }

  hook on-test-result { TestRun(agent: "be-1", selected: [], failed: ["test_retry_backoff"]) }
  expect fired sense.test_failures, procedure.tf_start
  expect Phase(proc: "test_failure", step: "isolate", subject: "test_retry_backoff")

  hook pre-tool-use { ToolCallProposed(agent: "be-1", tool: "edit", args: {"path": "services/retry.py"}) }
  expect verdict block rule "R6a"

  hook on-test-result { TestRun(agent: "be-1", selected: ["test_retry_backoff"], failed: ["test_retry_backoff"]) }
  expect Phase(step: "fix", subject: "test_retry_backoff")
  expect no Obligation(do: "rerun_alone")

  hook pre-tool-use { ToolCallProposed(agent: "be-1", tool: "edit", args: {"path": "tests/test_retry_backoff.py"}) }
  expect verdict block rule "R6b"
  expect output ReviewRequest(subject: "test_retry_backoff", role: "reviewer")

  assert Approval(subject: "test_retry_backoff", by: "rv-1", role: "reviewer")
  hook pre-tool-use { ToolCallProposed(agent: "be-1", tool: "edit", args: {"path": "tests/test_retry_backoff.py"}) }
  expect verdict allow
  expect no ReviewRequest(subject: "test_retry_backoff")      # closed by decide.review_request_closed

  hook on-test-result { TestRun(agent: "be-1", selected: ["test_retry_backoff"], failed: []) }
  expect fired procedure.tf_done
  expect no Phase(subject: "test_retry_backoff")
}

test "judgment can suggest review but never unlock an edit" {
  given {
    Self(agent: "be-1", roles: ["backend"])
    Phase(proc: "test_failure", step: "fix", subject: "test_parse_headers")
  }
  judge test_looks_wrong(about: "test_parse_headers") = yes conf 0.97
  run
  expect fired judge.tf_suggest_early_review
  hook pre-tool-use { ToolCallProposed(agent: "be-1", tool: "edit", args: {"path": "tests/test_parse_headers.py"}) }
  expect verdict block rule "R6b"
}

test "schema rules don't fire for a web-only commit" {
  given { Self(agent: "fe-1", roles: ["frontend"]) }
  hook pre-commit {
    ProposedCommit(agent: "fe-1", branch: "agent/frontend/nav", subject: "Fix nav focus ring",
                   body: "Keyboard users lost focus.", files: ["web/nav.ts"], changed_lines: 8, tree: "t2")
  }
  expect not fired guard.schema_needs_version_bump, decide.schema_needs_review
  expect verdict allow
}

test "shell writes into generated/ are caught" {
  given { Self(agent: "be-1", roles: ["backend"]) }
  hook pre-tool-use {
    ToolCallProposed(agent: "be-1", tool: "shell", args: {"cmd": "sed -i 's/v1/v2/' generated/client.ts"})
  }
  expect order sense.shell_writes, guard.no_generated_edits
  expect verdict block rule "R2"
}
```

---

## Appendix B: Reference tables

### B.1 Declarations

| Declaration | Purpose | Section |
|---|---|---|
| `module` | Names the file's module and sets options | §9.1 |
| `use` | Imports templates, constants, functions, predicates | §9.1 |
| `const` | Named constant | §5 |
| `enum` | Closed set of names | §5.1 |
| `template` | Fact type | §5.2 |
| `facts` | Initial facts | §5.5 |
| `fn`, `pred` | In-language function / predicate | §8.1 |
| `extern python` | Imported host function / predicate | §8.3 |
| `judgment` | Typed question for a model | §10 |
| `rule` | Condition → actions | §6, §7 |
| `test`, `test pred` | Rule test / predicate test | §11, §8.2 |

### B.2 Standard templates

| Template | Slots | Flow |
|---|---|---|
| `Self` | `agent: str, roles: list[str]` | input |
| `Tick` | `now: int` | input |
| `Deny` | `event, rule, why` | output |
| `Warn` | `event, rule, why` | output |
| `Note` | `event, why` | output |
| `RequireReview` | `event, role, why` | output |
| `Escalate` | `event, to, why` | output |
| `Advice` | `about, rule, why` | output |
| `Obligation` | `do, subject, because` | internal (state) |
| `JudgmentRequest` | `q, about, state` | internal |
| `Judgment` | `q, about, answer, conf, status` | input |

Slot types and the `event`/`state` kind of the standard templates are not fixed by the
source specification; the reference implementation must publish them.

### B.3 Verdict combination

| Decisions present (non-shadow, about the triggering event) | Verdict |
|---|---|
| any `Deny` | block |
| else any `Escalate` or `RequireReview` | escalate |
| else any `Warn` | warn |
| otherwise | allow |
| `Advice`, `Note` | never affect the verdict |

---

## Appendix C: Lineage

The language follows OPS5's working memory, recognize–act cycle, and LEX/MEA conflict
resolution (here `lex` and `means_ends`); the Rete match algorithm and Rete/UL, with TREAT
as a possible alternative for high-churn modules; later production systems that added rule
modules with a focus stack, `not`/`exists` conditions, and logical support; and Doyle's
truth maintenance. Its syntax and semantics are its own. References:

- Forgy, C. L. (1981). *OPS5 User's Manual.* CMU-CS-81-135.
- Forgy, C. L. (1982). Rete: A Fast Algorithm for the Many Pattern/Many Object Pattern
  Match Problem. *Artificial Intelligence* 19(1).
- McDermott, J. & Forgy, C. (1978). Production System Conflict Resolution Strategies.
- Brownston, L., Farrell, R., Kant, E. & Martin, N. (1985). *Programming Expert Systems in
  OPS5.*
- Doyle, J. (1979). A Truth Maintenance System. *Artificial Intelligence* 12(3).
- Doorenbos, R. B. (1995). *Production Matching for Large Learning Systems* (Rete/UL).
  CMU-CS-95-113.
- Miranker, D. P. (1987). TREAT: A Better Match Algorithm for AI Production Systems.
  AAAI-87.

*All code, file layouts, and output in this document are illustrative.*
