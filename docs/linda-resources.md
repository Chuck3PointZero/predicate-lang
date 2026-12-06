# Linda admission budgets

Every hosted space runs its rule program in the server process. Admission budgets
bound what callers can store, wait on, subscribe to and receive, and each command
runs under the engine's rule-firing budget. The server does not bound CPU time or
memory per command: a rule program or Python extern that loops inside one
firing, or allocates without bound, affects the whole server. Serve only trusted,
terminating rule programs and externs. To cap CPU and memory for a deployment, use
operating-system controls around the server process (for example a container or
cgroup limits).

```sh
python -m linda serve --keys keys.json --cert cert.pem --key key.pem
```

An embedder can use `await start(keys=table, limits=Limits(...))`. Import `Limits`
from `linda.limits`. API keys establish the principals used for quotas.
Development/open mode still has global limits, but its caller-supplied client
labels do not establish authenticated identities.

Bare `Space(program)` remains the trusted synchronous simulation primitive.
Embedders can opt into budgets with `Space(program, quotas=Quotas(limits))`.
Hosted `Spaces`/`start()` always supply quotas; a network caller cannot select
the unmetered embedding path. Keeping unhosted simulations out of accounting
avoids repeatedly scanning their internal working memory.

Trusted project source and externs must remain immutable while the service runs;
restart to adopt a new project. Python externs remain trusted executable code with
the process's OS permissions. Admission budgets do not grant permission to execute
arbitrary untrusted Python or replace an OS filesystem/network sandbox.

## Default budgets

Numbers below describe application admission and the supported runner. The
configuration is validated as positive finite values; counts/bytes are integers.
The `space`, `principal`, and `global_limits` dictionaries override individual
resource defaults. A principal is the authenticated key holder across its clients
and spaces. Tuples retain their submitting writer so storage can be charged
to that principal. Tuples in an administrative snapshot with no writer are charged to
the open principal.

| Resource | Per space | Per principal across spaces | Global |
| --- | ---: | ---: | ---: |
| Stored tuples | 10000 | 5000 | 40000 |
| Serialized tuple records | 8 MiB | 4 MiB | 32 MiB |
| Pending waits | 1024 | 512 | 4096 |
| Serialized waiting records | 2 MiB | 1 MiB | 8 MiB |
| Subscriptions | 1024 | 512 | 4096 |
| Serialized subscription records | 2 MiB | 1 MiB | 8 MiB |
| Ownership claims | 1024 | 512 | 4096 |
| Serialized claim records | 2 MiB | 1 MiB | 8 MiB |
| Retained client identities | 256 | 128 | 1024 |
| Mailbox slots, including subscribed clients | 128 | 64 | 512 |
| Queued notification bytes | 4 MiB | 2 MiB | 16 MiB |
| Active operations/connections | 128 | 64 | 512 |

The runner additionally caps all live transports at the global connection limit,
including idle sockets and slow response readers, with a 15-second keep-alive.
Global ingress limits apply before authentication/body parsing. Request handlers
and operation admission have separate rolling one-second rate windows: 500 per
space, 250 per principal, and 2000 global. This also bounds unauthenticated
request handling; per-principal fairness begins after authentication.

Additional defaults:

- At most eight retained spaces.
- At most 64 KiB of serialized request fields/args/identifiers/control data,
  128 aggregate fields/arguments, eight eval fields, and 2000000 aggregate eval
  work units. Work weights account for bounded numeric loop sizes and input
  lengths; they are admission estimates, not execution deadlines. HTTP
  bodies/WebSocket frames have a 1 KiB envelope allowance.
- At most 1 MiB / 1024 messages of projected delivery fanout for `out`, `eval`,
  and `event`. This includes the initiating reply, every waiting reader/taker
  reply, and subscription notifications. Admission conservatively counts all
  waiters and subscriptions, including patterns which might not match; it also
  reserves JSON envelope/escaped identifier bytes and bounded eval output.
  A rejection leaves tuples, waiters, subscriptions and
  their existing routes intact: there is no truncation after consuming waits.
  The small rejection response and internal cleanup/expiry are outside this
  tuple-producing fanout budget; mailbox limits still apply to notifications.
  Large existing-tuple subscriptions can use `existing=false`. HTTP debug
  inspection is rejected if its conservative projected output exceeds this byte
  budget; ordinary tuple-pattern reads and local administrative inspection remain.
- Each mailbox holds at most 1000 data notifications / 1 MiB, subject to the
  tighter principal/space/global aggregate byte limits.
- Closing a socket during revocation or shutdown waits at most two seconds
  (`close_timeout`, configurable up to 30 seconds).

Reservations precede mutation and remain charged while async work waits. Admission
uses conservative upper bounds for allocation and eval results, so a request may
be rejected even if matching a waiter would immediately consume its tuple. The
response explains which quota was reached; release capacity or retry rather than
assuming the request partially committed. Explicit cancellation, expiry, draining,
and idle pruning release capacity. Claims retain their existing persistent
ownership semantics; cleanup does not silently discard them to free space.

Expected admission failures return structured errors/429; oversized bodies use
413 and oversized WebSocket frames close with 1009. Mailbox overflow drops the
excess notification and emits a control record on the next drain:

```json
{"event": null, "kind": "overflow", "missed": 1, "resync": true}
```

This bounded marker reports loss and instructs the consumer to resynchronize.
It is separate from the data-message capacity. There is no silent deque eviction.
Live socket delivery uses transport backpressure, bounded by connection and
per-operation output limits. Internal disconnect/timeout cancellation bypasses
public admission rates so reaching a limit cannot prevent releasing a wait.

Limit events are structured and throttled by category. They include key holder,
space, a hashed request correlation ID, and outcome. Credentials, tuple contents,
and client-provided request IDs are not written to security events. Detailed
application/access logging still requires the credential controls documented in
the browser authentication guide.

## Faults and recovery

Exhausting the rule-firing budget, incomplete execution, or a runtime error faults
only that space. Active routes receive errors and no automatic empty replacement
is started. The space's tuples, waits and records remain inspectable by an
embedding administrator; a faulted command may have changed state before it
failed, so the current state is not proof that the operation rolled back.

The administrator must reconcile that state and the uncertain operation, then call
`space.recover(reviewed_tuple_slot_dicts)`. Claims and subscriptions are preserved,
failed waits are dropped, quotas are checked, and the replacement must initialize
to quiescence before it is accepted. Failed recovery preserves inspectable state.
There is no unauthenticated network reset endpoint, persistence guarantee, or
automatic retry.

Peer disconnects do not cancel an already admitted command: the host tracks it to
its outcome, then withdraws any resulting wait. Shutdown closes sockets, resolves
pending REST routes and closes managed spaces to further operations. Spaces keep
serial semantics; there is no transactional rollback of arbitrary native or extern
side effects.

The work implements OWASP API4 admission controls and the ASVS v5.0.0-15.2.2
defenses that apply to an in-process service. See
`tests/test_linda_resource_limits.py`, `tests/test_linda_delivery_budgets.py` and
`tests/test_linda_incomplete_execution.py` for bounded count/byte/rate, fanout,
overflow, firing-budget and fault evidence.

For shared deployments, use `--profile production` with `--keys` and TLS, and run
the server under OS resource limits. See
[deployment profiles](linda.md#5-running-the-server) for direct TLS and the explicit
loopback TLS-terminating proxy configuration. Development and standalone embedding
remain available without claiming production validation.
