# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Bounded, one-use WebSocket handshake tickets and credential-safe access logs."""
from dataclasses import dataclass
import json
import secrets
import time

from aiohttp.abc import AbstractAccessLogger

from .keys import Grant, digest


@dataclass(frozen=True)
class Ticket:
    key_digest: str
    grant: Grant
    space: str
    client: str
    origin: str
    expires: float


class Tickets:
    def __init__(self, *, clock=time.monotonic, ttl=30, capacity=1000, per_key=32):
        if (any(type(value) is not int for value in (ttl, capacity, per_key)) or
                not 1 <= ttl <= 60 or not 1 <= per_key <= capacity <= 10000):
            raise ValueError("invalid ticket lifetime or capacity")
        self.clock, self.ttl = clock, ttl
        self.capacity, self.per_key = capacity, per_key
        self.pending = {}  # digest -> Ticket; never store primary keys or raw tickets

    def prune(self):
        now = self.clock()
        for key, ticket in list(self.pending.items()):
            if ticket.expires <= now:
                del self.pending[key]

    def issue(self, key_digest, grant, space, client, origin):
        self.prune()
        if (len(self.pending) >= self.capacity or
                sum(t.key_digest == key_digest for t in self.pending.values()) >= self.per_key):
            raise ValueError("WebSocket ticket capacity exceeded; retry after expiry")
        value = secrets.token_urlsafe(32)
        self.pending[digest(value)] = Ticket(key_digest, grant, space, client, origin,
                                             self.clock() + self.ttl)
        return value

    def take(self, value, *, keys, space, client, origin):
        self.prune()
        if not value or len(value) > 128:
            return None
        key = digest(value)
        ticket = self.pending.get(key)
        if ticket is None:
            return None
        if keys.by_digest.get(ticket.key_digest) != ticket.grant:
            self.pending.pop(key, None)
            return None
        if (ticket.space, ticket.client, ticket.origin) != (space, client, origin):
            return None
        # No await between validation and consumption: one event-loop owner.
        self.pending.pop(key)
        return ticket


class SafeAccessLogger(AbstractAccessLogger):
    """Omit query strings, headers, and bodies, including rejected URL credentials."""
    def log(self, request, response, elapsed):
        self.logger.info("%s %s %s %.3fs", request.method, json.dumps(request.path),
                         response.status, elapsed)
