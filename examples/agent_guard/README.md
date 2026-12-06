# Agent guard: policy and trusted file operations

`ToolCallProposed` describes an operation; the host must enforce its verdict.
The example permits structured `edit`/`write` proposals. All other tools,
including every shell command, escalate to a trusted host. The shell path helper
is diagnostic inference only: an empty list of inferred paths grants no access.
Integrations must not treat `allow` as permission for arbitrary commands; they must
use structured operations or supply a separate enforceable OS sandbox.

Path operators now normalize lexical POSIX `.`/`..` components. Filesystem
authorization additionally needs the actual workspace and file-opening boundary.
`host.py` provides `GuardedWriter(workspace, engine, capabilities=...)` as a narrow
Linux/POSIX implementation: it derives the actor from trusted `Self`, canonicalizes paths,
rejects workspace escapes, evaluates the policy, and writes only on `allow`.
It opens each component relative to a pinned parent descriptor with
`O_NOFOLLOW`, rejecting parent/leaf symlinks, hard links, and non-regular targets
before truncation. Parent directories must already exist.

The host owns the workspace namespace and policy source/engine. Callers may
provide paths and text, but cannot rename directories, replace policy, modify
`Self`/ownership facts, or run other processes. Store trusted policy outside the
writable workspace. Descriptor-based opening prevents a symlink swap between
authorization and opening from redirecting the write. This host does not isolate
an independently running malicious process with namespace-modification rights;
that deployment needs OS sandboxing and filesystem permissions as well.

Use the writer as a context manager to release the root descriptor. Text writes
replace the authorized file in place and are not transactionally atomic on I/O
failure. No shell command is executed by this host. See
`tests/test_agent_guard_security.py` for harmless end-to-end writes and adversarial
path/role/link checks.


## Explicit host grants

The host must now supply immutable `HostCapabilities` from trusted configuration;
there is no implicit workspace-wide grant. This is a deliberate constructor change
for integrations using the earlier two-argument example. Grant the smallest required
set of exact files or directories; policy can narrow a grant but cannot widen it.

```python
from predicate.runtime.capabilities import HostCapabilities, ResourceGrant

capabilities = HostCapabilities("worker", {
    ResourceGrant("write", "services", recursive=True),
    ResourceGrant("write", "notes.txt"),
})
with GuardedWriter(workspace, engine, capabilities=capabilities) as writer:
    writer.execute({"operation": "write", "path": "services/new.txt", "content": "hello"})
```

The actor must equal the engine's host-controlled `Self`. `execute` accepts exactly
`operation`, `path`, and `content`: request-supplied identity, policy, grants, extra
fields and unknown operations are rejected. The only supported host operation is
`write`; a policy-level `edit` proposal is not an implementation of an edit tool.
Each actual write rechecks the immutable grant and the policy verdict immediately
before descriptor-based opening. `warn`, `block` and `escalate` do not write.
Empty grants deny everything. Recursive grants require an explicit flag; granting
`services` does not grant `services_extra`. Reconfiguration/revocation is a trusted
host action: close the writer and create one with the replacement grant snapshot.

The supported adapter inventory, deployment permission boundary, and requirements
for additional tools are in [host capabilities](../../docs/host-capabilities.md).
