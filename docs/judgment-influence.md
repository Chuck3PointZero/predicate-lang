# Advisory judgment dependency analysis

P0410 applies across rules and modules, including raw Judgment patterns,
`judged`/`abstained`, negation, exists, forall, alternative branches, and nested
actions. The compiler computes a fixed point of templates that a judgment can
influence by assertion, modification, or retraction. Reading typed references
also reads their declared referent templates. Diagnostics include a dependency
path from Judgment to the rejected rule.

Influenced rules cannot assert Deny, mutate/retract a decision or its logical
support, or interrupt/reorder decision evaluation with halt/focus. A second
backward dependency analysis identifies support of logically derived decisions;
this prevents indirect withdrawal through truth maintenance. Advice, Warn, and
Escalate assertions remain valid, as do independent deterministic denials.

The analysis is conservative at template granularity: different slot values or
branches do not establish independent influence domains. Use separate templates
for advisory state and deterministic decision state. This can reject programs
whose independence would require a more precise proof. Keep facts terminate
backward logical-support propagation but do not erase forward influence.

This is a static guarantee over declared fact dependencies and language actions.
It does not sandbox Python externs or prove their purity, inspect arbitrary host
side effects, or infer undeclared reference types in standard-template slots.
The host and extern purity contract still applies.
