# Linda security audit events

`linda.audit.SecurityAudit` defines the application event stream for hosted Linda.
It supplements the credential-safe HTTP access logger and the existing quota
warnings. It is not an installed log collector, retention service, or alerting
system. Operators must configure those components for their deployment.

Pass an instance to `linda.start(audit=audit)` or `KeyTable(entries, audit=audit)`.
The service shares one audit instance between its transport, grant administration,
and parent-side backend lifecycle. A custom sink receives one dictionary per
accepted event and must return promptly. The default sink writes compact JSON at
INFO level to Python logger `linda.security`; enable this level and route it to an
approved handler. Use a bounded collector/queue if export can block. Never add
request headers, bodies, raw URLs, exception text, keys, digests, or tickets in a
wrapper around the sink.

```python
from linda.audit import SecurityAudit

# `export_record` must be a bounded, prompt application integration.
audit = SecurityAudit(export_record, per_second=100)
runner, url, spaces = await linda.start(keys=keys, audit=audit)
```

Each v1 record contains `event`, an ISO-8601 UTC `timestamp`, `actor`, `space`,
`subject`, `outcome`, a fixed `reason` category, a server-generated 32-hex
`correlation`, `suppressed`, and `sink_failures`. Names are limited to 64 plain
characters; invalid or untrusted identities become `unknown`. Authentication
failures use unknown actor and space. An authorization denial identifies a known
key holder but does not log an arbitrary requested space. Successful auth identifies
the granted holder and space. Records omit operation arguments and tuple contents.
All event/reason/outcome categories come from finite allowlists.

HTTP and WebSocket handshake responses expose the generated correlation as
`X-Request-ID`; incoming IDs are ignored. Parent-side command failures inherit that
request correlation. Session expiry/revocation uses the original handshake
correlation. Administrative calls accept optional `actor` and `correlation`
arguments; their default `administrator` is a host role, not proof of a particular
human's authenticated identity. The embedding host must supply an authenticated
operator identity when it needs that attribution.

| Event | Outcomes and reason categories | Owner |
|---|---|---|
| `authentication` | success `accepted`; failure `invalid_credentials`, `url_credentials` | transport resolution |
| `authorization` | denied `space_denied`, `origin_denied` | transport resolution |
| `ticket_rejected` | denied `invalid_ticket`, `capacity` | ticket handshake/issuance |
| `session_closed` | denied `expired`, `revoked` | WebSocket lifecycle |
| `grants_replaced` | success `replaced`; failure `invalid_grants` | KeyTable administration |
| `grant_revoked` | success `revoked`; denied `not_found` | KeyTable administration |
| `space_fault` | failure `execution_failed` | space backend |
| `administrative_recovery` | attempted `requested`; success `completed`; failure `failed` | explicit host recovery |
| `suppression` | observed `rate_limited`, `sink_failed` | audit budget and maintenance |

A service audit instance admits at most `per_second` events in a one-second
window. It keeps fixed counters rather than per-actor/request maps. Suppressed
records are counted, saturating at signed 64-bit maximum; the next delivered record
reports the count. Maintenance emits a summary after the window even if a burst
has ended. Sink exceptions cannot change authentication/authorization decisions;
`audit.sink_failures` counts failed writes and the next successful record reports
that count. This preserves availability but can lose individual records during a
sink outage. Alert on nonzero suppression and export failures; choose the budget
and collector capacity for expected production traffic. Correlations and names are
search fields, not metric labels.

The deployment owner must define and test retention duration, access control,
protected off-host export, deletion policy, reliable clock synchronization, sink
health monitoring, alert thresholds, and incident review access. Keep key-table
configuration/change approvals separately if a complete grant-change history is
required: the event stream records the transition, not the full grants. Ordinary
shutdown is not reported as an execution fault. Grant constructors and local
unhosted computation are not substitutes for administrative authentication.

Regression coverage is in `tests/test_linda_security_audit.py`, alongside existing
access-log, ticket, quota, recovery, and worker lifecycle tests. This supplies
application evidence for OWASP logging controls; operational ASVS evidence still
requires the deployed collector and monitoring configuration.
