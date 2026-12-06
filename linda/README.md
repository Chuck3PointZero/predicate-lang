# `linda`: a tuple-space service written in `.pred`

The tuple space is the `.pred` program in [`space/`](space/). This package is its host:
- a REST and WebSocket server, with named spaces and API keys;
- clients, including a runner for client programs written in `.pred`;
- a command line.

**Full documentation: [`docs/linda.md`](../docs/linda.md).**

```sh
python -m linda serve --port 8765          # add --cert/--key for HTTPS/WSS, --keys for API keys
python -m linda keys new --file keys.json --name alice --space alpha
python -m linda test                       # the space's .pred tests
```

```
linda/
  space/              the tuple space, a .pred project
    rules/fields.pred   tuple fields, pattern matching, index keys
    rules/evalfns.pred  the functions `eval` may call
    rules/space.pred    out, in, rd, inp, rdp, eval, cancel, claim
    rules/events.pred   event, renew, unevent: leased subscriptions
    rules/*.test.pred   26 tests
  server.py           REST + WebSocket host (aiohttp), spaces, keys, leases' clock
  client.py           REST and WebSocket connectors; run_program for .pred clients
  wire.py             JSON tuples <-> the space's (kind, text) fields
  keys.py             the static key table (SHA-256 digests only)
  __main__.py         python -m linda
```

Applications: [`examples/linda`](../examples/linda/) (a bag of tasks with `.pred`
workers, master, evaluator and monitors), [`examples/qbf`](../examples/qbf/) (QBF
agents that coordinate only through a space), [`examples/jobshop`](../examples/jobshop/)
(machine agents scheduling a job shop) and [`examples/travel_team`](../examples/travel_team/)
(a planner that writes tasks for a pool of workers and replans on cancellations).
Integration tests: `tests/test_linda.py`.
