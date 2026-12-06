# Hosted space-service contract

Hosted REST/WebSocket handlers use `Spaces.service(name)` and the `SpaceService`
protocol in `linda/service.py`. Its operations have explicit async signatures:
`submit`, `cancel`, `tick`, `recover`, and `close`. There is no runtime awaitability
inspection or string-based method dispatch. `SpaceAdapter` adapts the synchronous
`Space` backend.

`submit`, `cancel`, `tick`, and `close` return `CommandResult` with a tuple of
ordered deliveries, an `Outcome`, and a fault reason when the space is faulted.
The outcomes are `complete`, `pending`, `rejected`, and `faulted`. A rejected
request does not imply a space fault. A duplicate ID is rejected while its
original pending route remains owned by the original callback. A fault means
native state may be partial and requires inspection and explicit reconciliation;
it never implies rollback. Closing settles pending routes as faults and returns
the deliveries for the transport owner to send.

Ownership is deliberately unchanged:

| Resource | Owner and boundary |
| --- | --- |
| Native inference | Backend; the service adapter wraps its synchronous calls |
| Routes and callback identity | Backend; transport uses `pending` and `owns_route` instead of editing route maps |
| Mailboxes and subscription retention | Backend; transport obtains a mailbox and owns its live connection callback |
| Reservations and usage | Backend/shared Quotas; service exposes usage for bounded inspection and `connect`/`disconnect` for connection accounting |
| Sending responses/notifications | Transport; returned deliveries preserve reply-before-notification ordering |
| Fault and partial state | Backend; `inspect` supplies local administrative evidence and `recover` accepts reconciled tuples |
| Space retirement | Backend through `close`; manager releases its space slot only after close finishes |
| Authentication and credential revocation | Transport before service lookup/allocation; adapters do not authorize callers |

The ticker calls service maintenance and then sends its deliveries. Outbound
queue/deadline policy is separate from this inference contract. Inspection returns
local snapshots containing tuple data; applications must not expose these records
to unauthenticated clients or treat them as security log entries.

Inspection returns the space's directly inspectable native state. Recovery
preserves claims and subscriptions and drops waits whose callers were already
failed. A failed recovery keeps the original fault evidence. The contract does not
promise that synchronous inference can be interrupted by an async deadline.

`Spaces.get(name)` and iteration still return the backend `Space` objects for
embedding and administration; `Space(program)` keeps synchronous methods and its
trusted, unlimited default.

`tests/test_linda_service_contract.py` checks submission, duplicate ownership,
cancellation, ticking, inspection, quota rejection, incomplete-run faults,
failed/successful recovery, and shutdown. The auth-before-allocation, REST/WebSocket
and security regression suites cover the transport side.
