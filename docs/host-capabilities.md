# Host capability contract

Predicate outputs are decisions and proposals. A result of `allow`, a planner's
selected action, or a model-generated operation is not itself an OS permission.
The host owns actor identity, immutable grants, policy source/engine, dispatch
handlers, credentials, and workspace namespace. Ordinary requests supply only
validated data. An adapter must require all of these before a side effect:

1. A supported operation with a closed request schema and host-selected handler.
2. A host-assigned grant for that actor, operation and canonical resource.
3. An `allow` verdict from the trusted policy at the operation boundary.
4. Resource-specific safe execution, such as pinned directory descriptors for
   file writes. Authorization is not a substitute for safe file opening.

`predicate.runtime.capabilities.HostCapabilities` provides a reusable, immutable
workspace-resource grant ceiling. Exact paths are the default; recursive access
is explicit. There are no operation wildcards and no automatic grants from role
names or inference output. Empty grants deny everything. An adapter must still
restrict its supported operations even when a host accidentally supplies an
unknown operation grant. No request may deserialize or install capability objects,
replace `Self`, modify policy facts, or register executable handlers.

## Supported adapter inventory

| Adapter | Identity, capabilities and resources | Trust and validation |
|---|---|---|
| `examples/agent_guard/host.py` | Host-controlled `Self.agent` plus matching immutable `HostCapabilities`; only `write` to explicitly granted relative workspace files/directories | Closed request schema, grant check, policy `allow`, POSIX pinned descriptors and no symlink following. `tests/test_agent_guard_security.py` covers allowed writes, denied/escalated policy, unsupported operations, immutable grants, path/link handling and identity mismatch. |
| `linda/client.py`, `examples/linda/host/` | Trusted host supplies server URL, optional bearer credential, space and client name; operation set is the Linda wire protocol | Authenticated server derives holder identity from its key table, authorizes space access, scopes client names, enforces writer claims and resource quotas. These adapters coordinate tuples; they do not execute model-supplied Python, shell or file operations. Deploy with the authenticated production profile, under OS CPU and memory limits, when hosting untrusted callers; open local examples confer no authentication guarantee. |
| `examples/linda_v1/host/` | Local compatibility/demo tuple service and clients | Minimal example, not the supported authenticated hosted deployment. No reusable host-file or shell capability is granted. Do not expose as an authenticated production boundary. |
| `examples/qbf/host/`, `examples/jobshop/host/`, `examples/shop3/host/`, `examples/travel_team/host/` | Trusted command-line operator selects local input files, generated benchmark/report output paths, solver configuration and in-process engines | Developer/benchmark orchestration and in-process tuple simulations, not a model tool adapter. QBF benchmarks may launch a fixed Python runner subprocess; report/generator scripts write operator-selected files with the process's OS permissions. Do not route untrusted proposals to these CLI entry points. Their output-file/subprocess authority is not represented as an agent grant. |
| Python extern functions and project loading | Trusted project author and embedding process; all permissions of that process | Externs may perform arbitrary Python operations. Neither a capability object nor an isolated Linda worker wraps or sandboxes arbitrary extern code. Review imported project code and constrain it at deployment. |

This inventory distinguishes the concrete agent side-effect boundary from trusted
simulation and developer utilities. The file writer is the supported example
that accepts untrusted host-operation proposals; its permitted effects all pass
through the grant and policy checks. There is no generic shell, HTTP, process,
credential-store or unrestricted filesystem tool adapter.

## Deployment responsibilities and new adapters

Authorization, resource limits and OS containment are separate controls.
Linda's admission budgets bound what callers can store and receive; they do not
bound CPU or memory, and they do not remove filesystem or network privileges from
Python. Run a service account with
only the necessary workspace permissions, keep policy and credentials outside
writable roots, constrain egress where needed, and use an external OS sandbox for
broader untrusted execution. An attacker controlling arbitrary Python or the
trusted workspace namespace is outside this cooperating-adapter contract.

Before adding a tool adapter, document its host identity source, closed operation
schema, grant semantics, exact resource namespace, policy evaluation point,
side-effect handler, credentials and OS permissions. Provide benign allow/deny,
escalation, unsupported-operation and grant-tampering tests using temporary
resources. Grants must be configured by the host and cannot be widened by an
agent/model response. Do not inherit generic execution rights from a file grant.
Revoke immutable grant snapshots by closing/replacing affected adapters; do not
keep an old live adapter after revocation. For network or process tools, design
resource-specific grant and execution controls instead of treating POSIX paths as
URLs or command lines.
