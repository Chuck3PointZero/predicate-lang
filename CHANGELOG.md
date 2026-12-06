# Changelog

## 1.0.0 — first public release

- The `.pred` language: specification (`docs/pred-language-spec.md`) and a four-part tutorial.
- Compiler from `.pred` to Python on CLIPS (via clipspy), with type checking, diagnostics and in-language tests.
- Runtime with judgments (`ask`) answered by an external worker (`predicate/judge`).
- Linda tuple-space service written in `.pred`, served over REST and WebSocket, with named spaces,
  API keys, leased subscriptions and single-writer tuple types.
- Examples: A*, TSP, QBF with cooperating agents, job-shop scheduling with machine agents,
  HTN planning (including a SHOP3 reimplementation checked against real SHOP3 runs), and more.
- Packaging: `pyproject.toml` builds the `predicate-lang` wheel with `predicate` and `linda` commands.
- Licensing: AGPL-3.0-only, with a commercial option (`LICENSING.md`) and a contributor agreement (`CONTRIBUTING.md`).
