# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Finite admission budgets shared by spaces, with reservations across awaits."""
from collections import Counter, deque
from dataclasses import dataclass, field
import hashlib
import json
import logging
import math
import time

from .identifiers import REQUEST_ID_BYTES, SCOPED_CLIENT_BYTES

from .audit import SecurityAudit


RESOURCE_DEFAULTS = {
    "tuples": 10000, "tuple_bytes": 8 * 1024 * 1024, "waits": 1024,
    "subscriptions": 1024, "claims": 1024, "clients": 256,
    "wait_bytes": 2 * 1024 * 1024, "subscription_bytes": 2 * 1024 * 1024,
    "claim_bytes": 2 * 1024 * 1024,
    "mailboxes": 128, "mailbox_bytes": 4 * 1024 * 1024, "connections": 128,
}


@dataclass
class Limits:
    spaces: int = 8
    request_bytes: int = 65536
    fields: int = 128
    eval_fields: int = 8
    eval_work: int = 2_000_000
    delivery_bytes: int = 1024 * 1024
    delivery_messages: int = 1024
    outbound_messages: int = 1024
    outbound_bytes: int = 1024 * 1024
    send_timeout: float = 2
    mailbox_items: int = 1000
    mailbox_bytes: int = 1024 * 1024
    rate_space: int = 500
    rate_principal: int = 250
    rate_global: int = 2000
    close_timeout: float = 2
    space: dict = field(default_factory=dict)
    principal: dict = field(default_factory=dict)
    global_limits: dict = field(default_factory=dict)

    def __post_init__(self):
        for name, values in (("space", RESOURCE_DEFAULTS),
                             ("principal", {k: max(1, v // 2) for k, v in RESOURCE_DEFAULTS.items()}),
                             ("global_limits", {k: v * 4 for k, v in RESOURCE_DEFAULTS.items()})):
            supplied = getattr(self, name)
            if set(supplied) - values.keys():
                raise ValueError("unknown resource limit")
            setattr(self, name, {**values, **supplied})
        for name, value in vars(self).items():
            values = list(value.values()) if isinstance(value, dict) else (value,)
            if name not in ("close_timeout", "send_timeout") and any(type(v) is not int for v in values):
                raise ValueError(f"{name} limits must be integers")
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                   not math.isfinite(v) or v <= 0 for v in values):
                raise ValueError(f"{name} limits must be positive and finite")
        for name in ("close_timeout", "send_timeout"):
            if getattr(self, name) > 30:
                raise ValueError("delivery and close deadlines must be at most 30 seconds")


class Limited(ValueError):
    pass


def size(value):
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode())


def actor(client):
    return client.split(":", 1)[0] if ":" in client else "open"


def measure(records):
    totals, owners, clients, subscribers = Counter(), {}, set(), set()
    for template, facts in records.items():
        for slots in facts:
            client = slots.get("writer", "") if template == "Tuple" else slots["client"]
            owner = actor(client)
            count = owners.setdefault(owner, Counter())
            clients.add(client)
            if template == "Subscription":
                subscribers.add(client)
            resource = {"Tuple": "tuples", "Waiting": "waits", "Subscription": "subscriptions", "Writer": "claims"}[template]
            totals[resource] += 1
            count[resource] += 1
            byte_resource = {"Tuple": "tuple_bytes", "Waiting": "wait_bytes",
                             "Subscription": "subscription_bytes", "Writer": "claim_bytes"}[template]
            length = size(slots)
            totals[byte_resource] += length
            count[byte_resource] += length
    return {"totals": totals, "owners": owners, "clients": clients, "subscribers": subscribers}


class Quotas:
    def __init__(self, limits=None, clock=time.monotonic, *, audit=None):
        self.audit = audit or SecurityAudit()
        self.limits, self.clock = limits or Limits(), clock
        self.spaces = {}
        self.pending = {}  # token -> (space name, actor, resource reservation)
        self.rates = {}
        self.logged = {}

    def resources(self, space, owner=None):
        result = Counter(space.usage["totals"] if owner is None else space.usage["owners"].get(owner, {}))
        clients = set(space.usage["clients"]) | space.mailboxes.keys()
        result["clients"] = sum(owner is None or actor(c) == owner for c in clients)
        boxes = [b for c, b in space.mailboxes.items() if owner is None or actor(c) == owner]
        mailbox_clients = set(space.mailboxes) | space.usage["subscribers"]
        result["mailboxes"] = sum(owner is None or actor(c) == owner for c in mailbox_clients)
        result["mailbox_bytes"] = sum(b.bytes for b in boxes)
        result["connections"] = space.connections if owner is None else space.connection_owners[owner]
        return result

    def check(self, space, owner, extra, *, validate=False):
        local, principal, global_ = self.resources(space), Counter(), Counter()
        for current in self.spaces.values():
            principal.update(self.resources(current, owner))
            global_.update(self.resources(current))
        for name, principal_name, delta in self.pending.values():
            global_.update(delta)
            if name == space.name:
                local.update(delta)
            if principal_name == owner:
                principal.update(delta)
        for usage, bounds, scope in ((local, self.limits.space, "space"),
                                     (principal, self.limits.principal, "principal"),
                                     (global_, self.limits.global_limits, "global")):
            for resource in (bounds if validate else extra):
                amount = extra.get(resource, 0)
                if (validate or amount > 0) and usage[resource] + amount > bounds[resource]:
                    raise Limited(f"{scope} {resource} quota exceeded")

    def rate(self, space, owner, kind="operation"):
        now = self.clock()
        for key in list(self.rates):
            queue = self.rates[key]
            while queue and queue[0] <= now - 1:
                queue.popleft()
            if not queue:
                del self.rates[key]
        keys = [(kind + ":global", self.limits.rate_global),
                (kind + ":space:" + space.name, self.limits.rate_space),
                (kind + ":actor:" + owner, self.limits.rate_principal)]
        if any(len(self.rates.get(key, ())) >= cap for key, cap in keys):
            raise Limited("request rate quota exceeded")
        for key, _cap in keys:
            self.rates.setdefault(key, deque()).append(now)

    def reserve(self, space, client, rid, op, fields, args, *, existing=True, target="", lease=0):
        limit, owner = self.limits, actor(client)
        if len(client.encode()) > SCOPED_CLIENT_BYTES:
            raise Limited(f"scoped client identifiers must fit {SCOPED_CLIENT_BYTES} bytes")
        if len(rid.encode()) > REQUEST_ID_BYTES:
            raise Limited(f"request identifiers must fit {REQUEST_ID_BYTES} bytes")
        if len(fields) + sum(len(a) for a in args) > limit.fields:
            raise Limited("aggregate field count exceeded")
        length = size((fields, args, client, rid, target, lease))
        if length > limit.request_bytes:
            raise Limited("request byte quota exceeded")
        work, evaluations = 0, 0
        for index, (kind, name) in enumerate(fields):
            if kind != "eval" or op != "eval":
                continue
            evaluations += 1
            values = args[index] if index < len(args) else ()
            if name in ("factorial", "fib", "count_primes") and values:
                number = int(values[0][1])
                work += number * number // (100 if name == "fib" else 1)
            else:
                work += sum(len(text) ** 2 for _kind, text in values) + 1
        if evaluations > limit.eval_fields or work > limit.eval_work:
            raise Limited("aggregate eval work quota exceeded")
        extra = Counter()
        if op in ("out", "eval"):
            extra["tuples"] = 1
            # Known bounded eval functions produce at most 4096 digits each;
            # Unicode upper can expand strings. Reserve conservatively before run.
            extra["tuple_bytes"] = (2 * size(fields) + 512 if op == "out" else
                                     6 * length + evaluations * 8192 + 512)
        if op in ("in", "rd"):
            extra["waits"] = 1
            extra["wait_bytes"] = 2 * length + 1024
        if op == "event":
            extra["subscriptions"] = 1
            extra["subscription_bytes"] = 2 * length + 1024
        if op == "claim":
            extra["claims"] = 1
            extra["claim_bytes"] = 2 * length + 512
        live_clients = set(space.usage["clients"]) | space.mailboxes.keys()
        if extra and client not in live_clients:
            extra["clients"] = 1
        if op == "event" and client not in space.mailboxes and client not in space.usage["subscribers"]:
            extra["mailboxes"] = 1
        self.delivery(space, client, rid, op, fields, args, existing=existing)
        self.check(space, owner, extra)
        self.rate(space, owner)
        token = object()
        self.pending[token] = (space.name, owner, extra)
        return token

    def delivery(self, space, client, rid, op, fields, args, *, existing=True):
        """Bound tuple-producing outputs before mutation, including all reply paths.

        Counting every waiter/subscriber is deliberately conservative: admission
        does not duplicate the native pattern matcher or evaluate user functions.
        """
        if op not in ("out", "eval", "event"):
            return
        totals, limit = space.usage["totals"], self.limits
        # Escaped 128-byte identifiers, a scoped subscription ID and fixed JSON
        # keys fit this envelope. Tuple fields are accounted for separately.
        envelope = 2048
        messages, delivery_bytes = 1, envelope  # initiating reply, including eval's tuple
        if op in ("out", "eval"):
            evaluations = sum(kind == "eval" for kind, _ in fields) if op == "eval" else 0
            tuple_bytes = (2 * size(fields) + 512 if op == "out" else
                           6 * size((fields, args, client, rid)) + evaluations * 8192 + 512)
            recipients = totals.get("waits", 0) + totals.get("subscriptions", 0)
            messages += recipients
            delivery_bytes += recipients * (tuple_bytes + envelope)
            # Eval returns the tuple. Out's normal reply is empty, but an
            # ownership denial can echo its tuple-type key in the status.
            delivery_bytes += tuple_bytes
        elif existing:
            messages += totals.get("tuples", 0)
            delivery_bytes += totals.get("tuple_bytes", 0) + (messages - 1) * envelope
        if messages > limit.delivery_messages or delivery_bytes > limit.delivery_bytes:
            raise Limited("delivery fanout quota exceeded; reduce waiting readers/subscriptions or use existing=false")

    def release(self, token):
        self.pending.pop(token, None)

    def mailbox(self, space, client):
        extra = {"mailboxes": 0 if client in space.usage["subscribers"] else 1}
        if client not in space.usage["clients"]:
            extra["clients"] = 1
        self.check(space, actor(client), extra)

    def connect(self, space, client):
        self.check(space, actor(client), {"connections": 1})
        self.rate(space, actor(client), "connection")
        space.connections += 1
        space.connection_owners[actor(client)] += 1

    def disconnect(self, space, client):
        space.connections -= 1
        owner = actor(client)
        space.connection_owners[owner] -= 1
        if not space.connection_owners[owner]:
            del space.connection_owners[owner]

    def log(self, space, client, rid, reason):
        now = self.clock()
        category = reason.split(" quota")[0]
        key = category if category in self.logged or len(self.logged) < 32 else "other limits"
        if now - self.logged.get(key, -math.inf) >= 1:
            self.logged[key] = now
            logging.getLogger("linda.security").warning(json.dumps({
                "event": "resource_limit", "actor": actor(client),
                "space": space if isinstance(space, str) else space.name,
                "request": hashlib.sha256(rid.encode()).hexdigest()[:16], "reason": reason}))
