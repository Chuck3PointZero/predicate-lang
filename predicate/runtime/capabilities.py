# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Host-owned grants for structured operations on workspace resources.

This is an authorization boundary for cooperating adapters, not a Python or OS
sandbox. Trusted host code owns these objects and the policy engine. Requests
supply operations/resources, never identity, grants, or executable handlers.
"""
from dataclasses import dataclass, field
import posixpath
import re


def workspace_resource(path):
    """Canonical relative POSIX resource; no namespace escape or empty target."""
    if not isinstance(path, str) or not path or any(c in path for c in ("\x00", "\\", "\n", "\r")):
        raise ValueError("a resource must be a nonempty POSIX workspace path")
    name = posixpath.normpath(path)
    if name in (".", "..") or name.startswith(("/", "../")):
        raise ValueError("resource escapes the workspace")
    return name


@dataclass(frozen=True)
class ResourceGrant:
    """One operation on an exact path, or an explicitly recursive directory.

    ``ResourceGrant('write', '.', recursive=True)`` explicitly grants the whole
    workspace. There are no implicit wildcard operations or recursive grants.
    """
    operation: str
    resource: str
    recursive: bool = False

    def __post_init__(self):
        if not isinstance(self.operation, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", self.operation):
            raise ValueError("a capability operation must be a plain name")
        if not isinstance(self.recursive, bool):
            raise TypeError("recursive must be boolean")
        name = "." if self.resource == "." and self.recursive else workspace_resource(self.resource)
        object.__setattr__(self, "resource", name)

    def permits(self, operation, name):
        return self.operation == operation and (
            self.resource == name or self.recursive and (
                self.resource == "." or name.startswith(self.resource + "/")))


@dataclass(frozen=True)
class HostCapabilities:
    """An immutable snapshot of host-assigned actor identity and grants.

    Empty grants deny everything. Authorization only checks the grant ceiling;
    the adapter must additionally apply its own supported-operation validation,
    policy verdict, and safe resource-opening procedure at every operation.
    """
    actor: str
    grants: frozenset[ResourceGrant] = field(default_factory=frozenset)

    def __post_init__(self):
        if not isinstance(self.actor, str) or not self.actor or any(c in self.actor for c in "\x00\r\n"):
            raise ValueError("a host-controlled actor name is required")
        grants = frozenset(self.grants)
        if any(not isinstance(grant, ResourceGrant) for grant in grants):
            raise TypeError("grants must contain ResourceGrant values")
        object.__setattr__(self, "grants", grants)

    def authorize(self, operation, resource):
        name = workspace_resource(resource)
        if not any(grant.permits(operation, name) for grant in self.grants):
            raise PermissionError("operation is outside the host-assigned resource grants")
        return name
