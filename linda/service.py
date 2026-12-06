# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Explicit async host contract for the Linda space backend.

Adapters own no duplicate state: each backend owns routes, mailboxes, quota
reservations and retained records. The service owns the async call boundary;
transport code owns delivery of returned messages and connection lifetimes.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable, Protocol, TYPE_CHECKING, runtime_checkable

if TYPE_CHECKING:
    from .limits import Quotas
    from .server import Mailbox, Space

Delivery = tuple[Callable[[dict], Awaitable[None]], dict]


class Outcome(str, Enum):
    COMPLETE = 'complete'
    PENDING = 'pending'
    REJECTED = 'rejected'
    FAULTED = 'faulted'


@dataclass(frozen=True)
class CommandResult:
    deliveries: tuple[Delivery, ...]
    outcome: Outcome
    failure: str | None = None


@dataclass(frozen=True)
class Inspection:
    tuples: list
    waiting: list
    subscriptions: list
    records: dict
    failure: str | None


@runtime_checkable
class SpaceService(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def retiring(self) -> bool: ...
    @property
    def usage(self) -> dict: ...
    @property
    def last_used(self) -> float: ...
    async def submit(self, client: str, rid: str, **options) -> CommandResult: ...
    async def cancel(self, client: str, target: str) -> CommandResult: ...
    async def tick(self) -> CommandResult: ...
    async def recover(self, tuples: list[dict], *, actor: str = "administrator", correlation: str | None = None) -> None: ...
    async def close(self) -> CommandResult: ...
    def inspect(self) -> Inspection: ...
    def pending(self, client: str, rid: str) -> bool: ...
    def owns_route(self, client: str, rid: str, send: Callable) -> bool: ...
    def mailbox(self, client: str) -> Mailbox: ...
    def connect(self, client: str) -> None: ...
    def disconnect(self, client: str) -> None: ...
    def log(self, client: str, rid: str, reason: str) -> None: ...
    def prune(self) -> None: ...
    def idle(self) -> bool: ...


class SpaceAdapter:
    """Adapt the synchronous Space to the async service contract; hosted callers always await."""
    def __init__(self, backend: Space):
        self.backend = backend

    @property
    def name(self):
        return self.backend.name

    @property
    def retiring(self):
        return self.backend.retiring

    @property
    def usage(self):
        return self.backend.usage

    @property
    def last_used(self):
        return self.backend.last_used

    def _result(self, pairs, client=None, rid=None):
        failure = self.backend.engine.failure
        if failure:
            outcome = Outcome.FAULTED
        elif any(payload.get('id') == rid and payload.get('status', '').startswith('error:')
                 for _send, payload in pairs):
            outcome = Outcome.REJECTED
        elif client is not None and self.pending(client, rid):
            outcome = Outcome.PENDING
        else:
            outcome = Outcome.COMPLETE
        return CommandResult(tuple(pairs), outcome, failure)

    def inspect(self):
        return Inspection(self.backend.tuples(), self.backend.waiting(), self.backend.subscriptions(),
                          self.backend.records(), self.backend.engine.failure)

    def pending(self, client, rid):
        return (client, rid) in self.backend.routes

    def owns_route(self, client, rid, send):
        return self.backend.routes.get((client, rid)) is send

    def mailbox(self, client):
        return self.backend.mailbox(client)

    def connect(self, client):
        self.backend.quotas.connect(self.backend, client)

    def disconnect(self, client):
        self.backend.quotas.disconnect(self.backend, client)

    def log(self, client, rid, reason):
        self.backend.quotas.log(self.backend, client, rid, reason)

    def prune(self):
        self.backend.prune()

    def idle(self):
        return self.backend.idle()


    async def submit(self, client, rid, **options):
        return self._result(self.backend.submit(client, rid, **options), client, rid)

    async def cancel(self, client, target):
        return self._result(self.backend.cancel(client, target))

    async def tick(self):
        return self._result(self.backend.tick())

    async def recover(self, tuples, *, actor="administrator", correlation=None):
        self.backend.recover(tuples, actor=actor, correlation=correlation)

    async def close(self):
        from predicate.runtime.engine import PredRuntimeError
        self.backend.retiring = True
        return self._result(self.backend._fault(PredRuntimeError('server shutdown'), audit=False))

