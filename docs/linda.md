# Linda: a tuple-space service written in `.pred`

Linda is a coordination model: processes talk only by putting tuples into a shared space
and taking or reading them back by pattern. This repository's Linda service is a server
whose tuple space **is a `.pred` program** ([`linda/space`](../linda/space/)). The
Python package [`linda/`](../linda/) is its host: it exposes the space over REST and
WebSocket, adds spaces and API keys, and provides clients. Clients can be written in
anything that speaks HTTP; they can also be `.pred` programs themselves.

Spaces run in the server process. Serve only trusted, terminating rule programs; the
configurable [admission budgets and recovery contract](linda-resources.md) bound what
callers can store and receive, and OS limits on the server process bound CPU and memory.

| | |
|---|---|
| Operations | `out`, `in`, `rd`, `inp`, `rdp`, `eval`, `cancel`, `event`, `renew`, `unevent`, `claim` |
| Transports | REST (HTTP or HTTPS, with long-polling for blocking operations), WebSocket (WS or WSS) |
| Isolation | bounded named spaces, each a separate engine; access by API key |
| Used by | [`examples/linda`](../examples/linda/) (a bag of tasks), [`examples/qbf`](../examples/qbf/) (a team of QBF-solving agents), [`examples/jobshop`](../examples/jobshop/) (machine agents scheduling a job shop), [`examples/travel_team`](../examples/travel_team/) (a planner writing tasks for a pool of workers, with `claim`, `inp` and `event`) |

## Contents

1. Quick start
2. The model: operations and their semantics
3. Wire protocol (REST and WebSocket)
4. Spaces and keys
5. Running the server
6. Using it from Python
7. Writing a client in `.pred`
8. How the space works
9. Limits and known issues

## 1. Quick start

```sh
pip install clipspy aiohttp
python -m linda serve --port 8765                  # an open server, for development
```

```sh
curl -s localhost:8765/v1/out  -d '{"tuple": ["point", 3, 4.5]}'
curl -s localhost:8765/v1/rd   -d '{"pattern": ["point", {"?": "int"}, {"?": "float"}]}'
#   {"id": "…", "status": "ok", "tuple": ["point", 3, 4.5]}
curl -s localhost:8765/v1/in   -d '{"pattern": ["point", {"?": "int"}, {"?": "float"}]}'
curl -s localhost:8765/v1/eval -d '{"tuple": ["f", {"eval": "fib", "args": [40]}]}'
#   {"id": "…", "status": "ok", "tuple": ["f", 102334155]}
```

To see it coordinate real clients, run the bag-of-tasks demo: `.pred` workers, a master,
a subscriber and an `eval` user, over both transports:

```sh
python examples/linda/host/linda_demo.py
```

The command line:

```sh
python -m linda serve [--host 127.0.0.1] [--port 8765] [--cert cert.pem --key key.pem] [--keys keys.json]
python -m linda keys new --file keys.json --name alice --space alpha --space shared
python -m linda test                               # the space's own .pred tests
```

## 2. The model

A **tuple** is a list of typed values: `int`, `str`, `float`, `bool`. A **pattern** is a
list in which each field is either a value, which must be equal, or a **formal** that
matches any value of a kind: `{"?": "int"}`, `{"?": "str"}`, `{"?": "float"}`,
`{"?": "bool"}`, or `{"?": "any"}`. A pattern matches a tuple of the same length whose
fields all match.

| Op | Meaning |
|---|---|
| `out(t)` | Store a tuple. |
| `in(p)` | Take a matching tuple; block until one exists. |
| `rd(p)` | Read a matching tuple without taking it; block until one exists. |
| `inp(p)`, `rdp(p)` | Like `in` / `rd`, but answer `none` instead of blocking. |
| `eval(t)` | The server computes the tuple's eval fields with `.pred` functions, then stores it like `out`. |
| `cancel(rid)` | Withdraw one of your own blocked requests. Hosts use it for REST timeouts and dropped connections. |
| `event(p, lease)` | Subscribe. The reply is the subscription id and its expiry. Then every matching tuple is delivered as a copy: first those already in the space (unless `"existing": false`), then each new one from `out` or `eval`. |
| `renew(sub, lease)` | Extend a subscription's lease (owner only). |
| `unevent(sub)` | End a subscription (owner only). |
| `claim(type)` | Make a tuple type yours: from then on the space refuses `out` and `eval` of tuples whose first field is `type` from any other client. Unclaimed types stay shared. |

Semantics:

- **Which tuple.** Which matching tuple `in`/`rd` gets is unspecified, as in Linda.
- **Fairness.** Blocked requests are served fairly: blocked readers see a new tuple before
  a taker removes it, and among takers the one that has waited longest gets it.
- **`event` has `rd` semantics.** A notification is a copy and never removes anything. A
  subscriber sees a new tuple even when a blocked `in` takes it at once. An `event` reply
  always comes before the notifications that subscription produces.
- **Leases.** Leases are in milliseconds, capped at ten minutes. A lease that is not
  renewed expires, and the subscriber gets a final `"expired"` notification. Expiries are
  wall-clock milliseconds on the server's clock.
- **Disconnected subscribers.** Closing a WebSocket does not end its subscriptions.
  Notifications wait in the client's mailbox until it reconnects, polls, or the lease
  runs out.
- **`eval` functions.** `fib`, `factorial`, `square`, `add`, `count_primes`, `concat` and
  `upper`, defined in [`linda/space/rules/evalfns.pred`](../linda/space/rules/evalfns.pred).
  An unknown function is an error reply, not a stored tuple.
- **Ownership is opt-in.** With `claim`, one writer per tuple type is enforced by the
  space itself. The QBF agents rely on this so that no agent can forge another's
  results.

## 3. Wire protocol

On the wire a tuple is a JSON array: `["task", 3, 4.5, true]`. A formal is `{"?": kind}`.
An eval field names a function and its arguments: `{"eval": "fib", "args": [30]}`.

### REST

`POST /v1/{op}` with a JSON body. `/v1/...` is the space `default`;
`/v1/s/{space}/{op}` names another (§4).

| field | used by | meaning |
|---|---|---|
| `tuple` / `pattern` | all ops | the tuple or pattern (either name works) |
| `client` | all ops | the caller's name, which scopes `cancel`, `renew` and `unevent`; also taken from the `X-Linda-Client` header. Default: a fresh name per request. |
| `rid` | all ops | request id. Default: a fresh one. |
| `timeout` | `in`, `rd` | finite long-poll limit, 0–300 seconds (default 30; also applies to `/events`) |
| `target` | `cancel`, `renew`, `unevent` | the request id or subscription id |
| `lease` | `event`, `renew` | positive integer milliseconds, at most `2^63-1`; capped at 600000 |
| `existing` | `event` | deliver tuples already in the space (default `true`) |

The answer is `{"id", "status", "tuple"}`. The status is `ok`, `none`, `cancelled`,
`timeout`, or `error: …`. A blocking `in`/`rd` long-polls up to `timeout` seconds, then
withdraws the request and answers `timeout`. Clients simply re-issue it.

Numeric fields use JSON numbers: lease values must be integers; timeouts may be
fractional. Booleans, numeric strings, null, non-finite numbers, and out-of-range
values are rejected before request facts or routes are allocated. The same lease
validation applies to direct `Space.submit` callers. Clock values and derived
lease deadlines must fit non-negative signed 64-bit storage. Invalid requests
produce structured validation errors and leave the space usable.

Subscriptions over REST:

```sh
curl -s localhost:8765/v1/event   -d '{"client": "obs", "rid": "s1", "lease": 60000, "pattern": ["temp", {"?": "str"}, {"?": "int"}]}'
#   {"id": "s1", "status": "ok", "tuple": ["obs/s1", 1761222000000]}     subscription id, expiry
curl -s localhost:8765/v1/events  -d '{"client": "obs", "timeout": 30}'
#   {"status": "ok", "events": [{"event": "obs/s1", "kind": "match", "tuple": ["temp", "attic", 31], "seq": 7}]}
curl -s localhost:8765/v1/renew   -d '{"client": "obs", "target": "obs/s1", "lease": 60000}'
curl -s localhost:8765/v1/unevent -d '{"client": "obs", "target": "obs/s1"}'
```

The subscription id is `<client>/<rid of the event request>`. `POST /v1/events`
long-polls the client's mailbox and returns everything queued.

Debugging: `GET /v1/tuples` returns the space's tuples, blocked requests and
subscriptions; `GET /v1/health` returns `{"status": "ok"}`.

### WebSocket

`GET /v1/ws?client=NAME` (or `/v1/s/{space}/ws?client=NAME`). Each message is
`{"id", "op", "tuple" | "pattern", …}`, with the same fields as REST. Answers carry the
request's `id` and are pushed when they happen, including answers to blocked requests.
Notifications arrive on the same socket as `{"event", "kind", "tuple", "seq"}`, with no
`id`. Closing the socket withdraws its blocked requests.

## 4. Spaces and keys

The server hosts any number of **spaces**. Each is a separate tuple space with its own
engine, so tuples, blocked requests and subscriptions in one space cannot see or match
anything in another. The isolation comes from the engines being separate, not from rules
remembering to filter; the `.pred` program does not know about spaces at all.

- **Naming and lifetime.** Paths name the space: `/v1/s/{space}/…`, and plain `/v1/…` is
  the space `default`. Names are 1 to 64 characters from `A-Z a-z 0-9 _ . -`. A space
  comes into being on first use. It is dropped once it holds nothing (no tuples, waits,
  subscriptions or queued notifications) and has been idle for five minutes.
- **Keys.** With a key table (`--keys keys.json`), every request needs
  `Authorization: Bearer <key>` for a key granted that space.
  - A missing or unknown key gets 401; a key not granted the space gets 403.
  - Browsers exchange a header credential for a short-lived, single-use
    HttpOnly handshake cookie before opening a WebSocket. URL credentials are
    rejected. See [browser authentication](linda-browser.md) and the provided
    `examples/linda/browser.js` helper for the same-origin HTTPS flow.
  - Without a key table the server is open: use that for development only.
- **Shared spaces.** Several keys may share a space. Client names are scoped by key
  holder: alice's client `obs` is `alice:obs`, and its subscription ids look like
  `alice:obs/s1`. In a shared space anyone with access can read and take tuples (that is
  what sharing means). Only the subscriber can renew or end a subscription, and only the
  requester can cancel a blocked request.
- **The key file** stores only SHA-256 digests:

  ```json
  {"keys": [{"name": "alice", "sha256": "<hex digest>", "spaces": ["alpha", "shared"]}]}
  ```

  `python -m linda keys new --file keys.json --name alice --space alpha` makes a key,
  prints it once, and stores its digest.

## 5. Running the server

```sh
python -m linda serve --profile production \
  --host 0.0.0.0 --port 8443 --cert cert.pem --key key.pem --keys keys.json
```

| flag | default | |
|---|---|---|
| `--host` | `127.0.0.1` | interface to listen on |
| `--port` | `8765` | |
| `--cert`, `--key` | none | serve HTTPS and WSS with this certificate |
| `--keys` | none | key table; without one the development server is open |
| `--profile` | `development` | `production` validates authentication, quotas, and TLS before binding |
| `--trusted-proxy` | false | approved TLS termination on a loopback-only listener |
| `--public-origin` | none | canonical HTTPS browser origin; required with a trusted proxy |

The production profile refuses an empty or invalid key table,
nonfinite limits, and plaintext exposure. Direct TLS requires both certificate and
private key. The development defaults remain suitable for local examples and
trusted embedding; they do not establish a production deployment.

For a TLS-terminating proxy on the same host:

```sh
python -m linda serve --profile production --keys keys.json \
  --host 127.0.0.1 --port 8765 --trusted-proxy --public-origin https://linda.example.com
```

The proxy must enforce HTTPS, preserve `Authorization`, `Origin`, and cookies,
and be the only route from external callers to the loopback listener. Protect the
host and proxy configuration separately. This deliberately supports only a local
proxy; it does not trust arbitrary proxy IP ranges or `Forwarded`/`X-Forwarded-*`
headers. Browser Origin checks use the explicit canonical public origin. A Host or
forwarded header cannot opt a listener into proxy mode. Configure upstream upgrade
support and finite timeouts/buffers in the proxy as well.

Embedding uses the same checks: pass `profile="production"`
to `linda.start`, with `keys` and either `cert`/`key` or
`trusted_proxy=True, public_origin="https://linda.example.com"`. Mutable Limits are
revalidated and copied at startup. Direct `make_app`/`Space` construction remains a
trusted low-level embedding API; callers that own binding should use `start` when
they need these deployment checks.

The server checks leases against its own clock with a Tick every 100 ms.

## 6. Using it from Python

The package is importable when the repository root is on `sys.path`, which is the case
for `python -m …` run from the root.

**A server in your own program** (tests and demos do this):

```python
import linda

runner, url, spaces = await linda.start(port=0)       # any free port; returns its URL
...
spaces.get("default").tuples()                         # inspect a space
await runner.cleanup()
```

`linda.start(host, port, cert, key, program=None, tick_interval=0.1, keys=None,
idle_ttl=300.0)` returns the aiohttp runner, the base URL and the `Spaces` registry.
`keys` is a `KeyTable` or the path of a key file.

**A space without a network.** `linda.Space(linda.load_space_program(), clock=…)` is one
engine with a direct API:
- `submit(client, rid, op, fields, args, target, send, lease, existing)` runs one
  request and returns the replies to deliver;
- `tick()` advances time for the leases;
- `mailbox(client)` holds notifications.

The QBF example drives its agents this way, with a logical clock (`clock=lambda: 0`) so
that runs replay exactly ([`examples/qbf/host/qbf_run.py`](../examples/qbf/host/qbf_run.py)).

**Clients.** `linda.RestConnector` and `linda.WsConnector` send JSON requests and deliver
notifications to a callback. `linda.to_fields` and `linda.from_fields` convert between
JSON tuples and the space's internal `(kind, text)` fields.

## 7. Writing a client in `.pred`

`linda.run_program(server, transport, program, facts, name, …)` connects a `.pred`
program to a space. The program and the runner speak a small protocol:

| template | flow | meaning |
|---|---|---|
| `Op(tag, op, fields, args, target, lease, existing)` | output | a request; the runner sends it and retracts the fact |
| `Reply(tag, status, fields)` | input | the answer to the Op with that tag |
| `Event(sub, kind, fields, seq)` | input | a notification (after the program's first `event`) |
| `Tick(now)` | std event | wall-clock milliseconds (after the program's first `event`), for renewing leases |
| `Done(summary)` | output | the program is finished; the runner returns once every Op is answered |
| `Failed(tag, status)` | output | an error to report |

Mailbox overflow is a **control record**, not an `Event`: its wire shape is
`{"event": null, "kind": "overflow", "missed": N, "resync": true}`. The raw
connectors pass it to their notification callback. `run_program` terminates with
`linda.NotificationOverflow`; the exception exposes `missed` and `resync` and the
runner closes its connection and awaits its tasks. It never invents a subscription
ID or silently continues an incomplete stream. Repeated notices pending before
termination are coalesced, with a saturating missed count.

A host can catch `NotificationOverflow` to report loss and obtain a fresh snapshot
before explicitly starting a new run. A fresh subscription with `existing=true`
can supply current matches, but cannot replay missed transient tuples. Applications
requiring complete history must use their own durable source. Subscriptions retain
their documented lease lifetime after disconnect; a new run does not implicitly
cancel an old lease.

Fields use the space's encoding: `("int", "3")`, `("str", "task")`, `("?int", "")` for a
formal, `("eval", "fib")` for an eval field with its arguments in `args`. The bag-of-tasks
clients declare these templates in
[`examples/linda/client/rules/vocab.pred`](../examples/linda/client/rules/vocab.pred),
which is a good starting point. A worker that takes a task, squares it, and asks for the
next looks like this:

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

## 8. How the space works

The space is an ordinary `.pred` project, [`linda/space`](../linda/space/), with four
modules:

| module | what it does |
|---|---|
| `fields` | field kinds, `tuple_matches`, the index key `head_key` |
| `evalfns` | the functions `eval` may call |
| `space` | `out`, `in`, `rd`, `inp`, `rdp`, `eval`, `cancel`, `claim`; blocked requests and fair wake-ups |
| `events` | `event`, `renew`, `unevent`; leases and expiry (auto-focus, so subscribers are told before the space moves on) |

Every request is one `Request` event fact; the engine runs to quiescence; `Reply` and
`Notify` output facts go back to the host. A blocked request is a `Waiting` fact, which a
later `out` wakes. The behaviour in §2 is a handful of rules each:

- **Readers first.** `wake_reader` is in a higher salience band than `wake_taker`.
- **Longest-waiting taker.** `wake_taker` requires that no earlier waiter could take the
  same tuple (`not Waiting(seq: < s, …)`).
- **Copies to subscribers.** `out` asserts an `Arrived` marker that the `events` module
  turns into notifications, even when a taker removes the tuple at once.

**Indexing.** Matching a pattern is a function call (`tuple_matches`), which the rule
engine cannot index. So every tuple, blocked request and subscription carries an index
key: its arity, and its first field when that is a value. Every matching rule joins on
that key, and the engine hashes those joins: a request only meets tuples that share its
key. Two cases still scan:
- a pattern whose first field is a formal scans every tuple of that length;
- many tuples sharing one first field scan within it.

Put a constant tag first in hot patterns. Removing these limits is an open language
question (see "Patterns that arrive as data" in the language spec's
[open issues](pred-language-spec.md#162-open-issues-for-the-language)).

The space's 26 tests (`python -m linda test`) cover every operation, fairness,
subscriptions, leases, ownership and malformed requests.

## 9. Limits and known issues

- **No persistence.** Tuples live in memory; a restart empties every space.
- **One process, one event loop.** A long `eval` blocks every space while it runs.
- **Lease and mailbox caps.** Leases are capped at ten minutes. A mailbox keeps at most
  10,000 undelivered notifications per client; older ones are dropped.
- **Indexing** covers the first field only (§8).
- **Keys** are a static file; changing them needs a restart.
- **Versions.** The first version (out/in/rd/eval only) is kept, frozen, in
  [`examples/linda_v1`](../examples/linda_v1/).

## Failure containment and administrative recovery

Predictable invalid evals return `error:` replies before engine mutation.
`factorial` accepts 0..1000, `fib` 0..10000, and `count_primes` 0..1000;
numeric eval arguments are limited to 2048 characters. These limits keep the
supported operations within the runtime's conversion/resource envelope.

An unexpected hook or delivery failure faults that space. Pending requests get
error replies, subsequent mutations are refused, and other spaces and the lease
ticker continue operating. Event inputs and deferred actions are cleaned up, but
completed state mutations are **not rolled back**. Tuples and claims remain
available for inspection through the host and tuple inspection endpoint.

An administrator embedding the service can reconcile the retained state and call
`space.recover(tuple_slot_dicts)`, supplying the explicitly reviewed Tuple slot
records. Recovery creates and validates a replacement engine before swapping it
in, preserves all Writer claims and subscriptions, and drops failed pending
operations. There is no unauthenticated HTTP reset endpoint. Recovery is never
automatic: operators must resolve any partially committed tuple changes first.

Exhausting the rule-firing budget or halting before quiescence also faults the
space. The host checks the run outcome before delivering outputs, so a partial
run cannot silently lose a request or emit a misleading success. All active
routes receive an error and are removed. Any retained Waiting/Reply/Notify facts
are quarantined diagnostic state; they cannot execute or consume later tuples.
The operator must reconcile partial tuple changes and notification outcomes
before recovery. Recovery itself must reach quiescence before replacing the old
engine. Other spaces continue serving requests throughout containment.

### Request IDs across reconnects

A request ID must be unique among the client's pending requests and live
subscriptions. The Python WebSocket connector prefixes its counter with a fresh
connection UUID. Reconnecting with the same client name preserves old leases
and receives queued notifications; new subscriptions receive distinct IDs.
Repeated live subscription IDs and duplicate pending IDs return request errors
without replacing existing subscriptions or blocked requests.

WebSocket disconnect cleanup tracks the accepted request instance and owning
socket. A duplicate error cannot clear the original socket's tracking, and a
different connection cannot cancel its waits by reusing an ID. Internal timeout
and disconnect cancellations use fresh IDs checked against pending routes.

### Client transport failure

Connectors retain the first terminal transport or callback failure in `failure`;
`await connector.wait_failure()` observes it even when the background reader or
poller failed before the caller started waiting. Pending operations fail and their
registrations are removed. A failed connector cannot be reused. `run_program`
raises that failure and awaits request, ticker, and connection-task cleanup.
REST notification polling does not retry terminal HTTP, decoding, or callback
failures. The host may explicitly establish a new run after handling the failure.
Cancelling an individual request removes only that request's local registration;
closing the connector settles all requests. As before, server-side subscription
leases can survive a disconnect.

### Concurrent notification polls

An active `POST /events` poll retains its mailbox until it returns, times out, or
is cancelled, even when polling starts before the first subscription. Concurrent
polls for the same client compete for the shared batch: each notification is
returned once; other polls awakened by the same batch can return an empty list.
Use one poller per client when each response must contain notifications.

### Outbound delivery deadlines

Each WebSocket owns one ordered writer and a finite queue. `Limits.outbound_messages`
(default 1024) and `outbound_bytes` (default 1 MiB) include the message currently
being sent, measured as serialized JSON. `send_timeout` (default 2 seconds,
maximum 30) bounds each send. Socket I/O runs outside the maintenance ticker, so
one paused reader does not delay another space's lease expiry or key revocation.

Overflow or send failure closes the connection (1013 where the close handshake
can complete). Queued replies are not retried: an operation can have committed
before the connection fails, so reconnecting callers must reconcile its outcome.
Undelivered notifications increment the mailbox's bounded overflow/resync count;
clients must refresh their state. If a pending overflow control itself cannot be
sent, its original missed count is retained. Disconnect records these losses before
releasing the mailbox or awaiting route cleanup. Shutdown cancels and awaits the writer.

REST's reply-wait budget starts before command submission. Already admitted
commands finish under the rule-firing budget before cancellation cleanup; `timeout`
does not roll back a mutation. The server assumes trusted, terminating rule programs.

### Client and request identifier limits

Key holder names remain 1–64 ASCII characters from `A-Z a-z 0-9 _ . -`.
REST and native WebSocket raw client identifiers accept up to 128 UTF-8 bytes;
invalid UTF-8 or longer identifiers are rejected with HTTP 400 before creating a
space, mailbox, connection, or ticket. Browser ticket client names remain plain
ASCII names of 1–64 characters. Empty/omitted transport clients retain the existing
server-generated name behavior.

After authentication the server prefixes the raw name with the holder and `:`.
The internal admission bound is therefore 193 bytes (64 + 1 + 128), including a
129-byte scoped name for a maximum-length holder and browser client. Names are
never truncated. Scoping, request ownership and per-holder quotas are unchanged.
Embedded callers of `Space.submit` supply this internal representation directly.
Request IDs retain their independent 128-byte UTF-8 bound. Oversized client
names fail at the transport boundary, before an operation reaches admission.

### Security event integration

Hosted auth, ticket/session rejection, grant administration, backend faults, and
explicit recovery emit bounded structured events through `linda.audit.SecurityAudit`.
See [the event schema and deployment responsibilities](linda-audit.md) for field
redaction, request correlation, throttling counters, sink failure behavior, and
retention/export integration. Enable INFO for the `linda.security` logger or pass
a prompt bounded sink; the application does not install a monitoring service.
