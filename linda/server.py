# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The Linda server: the tuple space is the .pred program in `linda/space`; this host only
moves messages between the network and that program's engine.

Each space is a separate tuple space with its own engine, so nothing in one space can
see or match anything in another. Paths name the space: /v1/s/{space}/... (plain /v1/...
is the space "default"). With a key table (--keys, see linda.keys) every request
needs `Authorization: Bearer <key>` for a key granted that space; without one the
server is open, for development.

    REST       POST /v1/{out,in,rd,inp,rdp,eval,cancel}   JSON in, JSON out
               in/rd long-poll: the response waits for the tuple (or "timeout")
               POST /v1/{event,renew,unevent}            leased subscriptions
               POST /v1/events                           long-poll for notifications
    WebSocket  GET  /v1/ws?client=NAME                     {"id", "op", ...} messages;
               answers are pushed as they happen, including answers to blocked ops,
               and so are notifications ({"event": sub, "kind", "tuple", "seq"})
    Debug      GET  /v1/tuples, GET /v1/health

The host also keeps the program's clock: every request carries `now` (milliseconds), and
a ticker submits Tick events so unrenewed leases expire.

Run:  python -m linda serve --port 8765 [--cert cert.pem --key key.pem] [--keys keys.json]
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import os
import ssl
import time
import uuid
from collections import Counter, deque

from aiohttp import WSMsgType, web

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine, PredRuntimeError

from .keys import HOLDER_NAME, SPACE_NAME, KeyTable, digest
from .identifiers import RAW_CLIENT_BYTES, TICKET_CLIENT_MAX
from .auth import SafeAccessLogger, Tickets
from .outbound import Outbound
from .audit import context as audit_context
from .wire import WireError, from_fields, to_fields
from .limits import Limited, Limits, Quotas, actor, measure, size
from .service import SpaceAdapter, SpaceService

HERE = os.path.dirname(os.path.abspath(__file__))
SPACE_PROJECT = os.path.join(HERE, "space")         # the tuple space, written in .pred

SPACES_KEY = web.AppKey("spaces", object)
AUTH_KEY = web.RequestKey("linda_identity", object)
AUDIT_KEY = web.RequestKey("linda_audit_correlation", str)
OPS = ("out", "in", "rd", "inp", "rdp", "eval", "cancel", "event", "renew", "unevent", "claim")
MAILBOX = 10000                                     # undelivered notifications kept per client
MAX_INTEGER = (1 << 63) - 1                         # CLIPS signed integer storage
MAX_LEASE = 600000                                  # existing language-level ten-minute cap
MAX_TIMEOUT = 300                                   # seconds; bound long-poll resource lifetime


def checked_lease(value, op):
    """Validate before coercion/native storage; retain the documented lease cap."""
    if type(value) is not int or not 0 <= value <= MAX_INTEGER:
        raise WireError("a lease is a non-negative integer within signed 64-bit range")
    if op in ("event", "renew") and value == 0:
        raise WireError("a lease must be a positive number of milliseconds")
    return min(value, MAX_LEASE)


def checked_timeout(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WireError("timeout is a finite number between 0 and 300 seconds")
    try:
        seconds = float(value)
    except (ValueError, OverflowError):
        raise WireError("timeout is a finite number between 0 and 300 seconds")
    if not math.isfinite(seconds) or not 0 <= seconds <= MAX_TIMEOUT:
        raise WireError("timeout is a finite number between 0 and 300 seconds")
    return seconds


def checked_time(value, lease=0):
    if type(value) is not int or not 0 <= value <= MAX_INTEGER - lease:
        raise WireError("clock or lease deadline is outside signed 64-bit range")
    return value


def wall_ms():
    return int(time.time() * 1000)


class Mailbox:
    """Notifications for one client: pushed straight to its WebSocket when it has one,
    otherwise queued for POST /v1/events."""

    def __init__(self, space=None, client=""):
        self.items: deque = deque()
        self.space, self.client = space, client
        self.bytes = self.missed = 0
        self.waiters = 0                            # active REST polls own this mailbox
        self.push = None                            # async send(payload) of a live WebSocket
        self.ready = asyncio.Event()

    async def poll(self, timeout):
        """Hold the mailbox through a poll. Concurrent polls compete for one batch."""
        self.waiters += 1
        try:
            if not self.items and not self.missed:
                try:
                    await asyncio.wait_for(self.ready.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
            return self.take()
        finally:
            self.waiters -= 1

    def take(self):
        items = list(self.items)
        if self.missed:
            items.insert(0, {"event": None, "kind": "overflow", "missed": self.missed, "resync": True})
        self.items.clear()
        self.bytes = self.missed = 0
        self.ready.clear()
        return items

    def append(self, payload):
        bounded = self.space is not None and self.space.enforce_limits
        length = size(payload) if bounded else 0
        try:
            if bounded:
                limit = self.space.quotas.limits
                if len(self.items) >= limit.mailbox_items or self.bytes + length > limit.mailbox_bytes:
                    raise Limited("mailbox queue quota exceeded")
                self.space.quotas.check(self.space, actor(self.client), {"mailbox_bytes": length})
            elif len(self.items) >= MAILBOX:
                raise Limited("mailbox queue quota exceeded")
        except Limited:
            self.missed = min(self.missed + 1, (1 << 63) - 1)
        else:
            self.items.append(payload)
            self.bytes += length
        self.ready.set()


def load_space_program(project=None):
    project = project or SPACE_PROJECT
    path, _diags, proj = build(project)
    return load_program(path, proj.root)


def validate_eval(fields, args):
    """Reject predictable eval failures before the space's engine is mutated."""
    limits = {"factorial": 1000, "fib": 10000, "count_primes": 1000}
    unary = set(limits) | {"square", "upper"}
    numeric = set(limits) | {"square", "add"}
    for i, (kind, name) in enumerate(fields):
        if kind != "eval":
            continue
        values = args[i] if i < len(args) else ()
        if name in unary and len(values) != 1:
            return f"{name} requires one argument"
        if any(k not in ("int", "str", "float", "bool") for k, _ in values):
            return "eval arguments must be concrete values"
        if name in numeric:
            try:
                if any(len(text) > 2048 for _, text in values):
                    return "eval integer argument exceeds the supported size"
                numbers = [int(text) for _, text in values]
            except (TypeError, ValueError):
                return f"{name} requires integer arguments"
            if name in limits and not 0 <= numbers[0] <= limits[name]:
                return f"{name} argument must be between 0 and {limits[name]}"
    return None


class Space:
    """Owns the server engine. All calls happen on one event-loop thread, and each
    request runs to quiescence before the next (spec §12.1: one thread per engine)."""

    def __init__(self, program, clock=wall_ms, *, quotas=None, name="standalone"):
        # Direct Space is the existing trusted simulation/embedding primitive.
        # Hosted Spaces always supply the shared quota manager explicitly.
        self.enforce_limits = quotas is not None
        self.quotas, self.name = quotas or Quotas(), name
        if name not in self.quotas.spaces and len(self.quotas.spaces) >= self.quotas.limits.spaces:
            raise Limited("space count quota exceeded")
        self.engine = Engine(program, trace_limit=0)
        self.seq = itertools.count(1)
        self.clock = clock
        self.routes: dict[tuple[str, str], callable] = {}   # (client, rid) -> async send(payload)
        self.mailboxes: dict[str, Mailbox] = {}
        self.connections = 0                        # open WebSockets and REST requests
        self.connection_owners = Counter()
        self.last_used = time.monotonic()
        self.retiring = False
        self.usage = measure(self.records())
        if self.enforce_limits:
            self.quotas.spaces[name] = self

    def records(self):
        return {name: [dict(f.slots) for f in self.engine.facts(name)]
                for name in ("Tuple", "Waiting", "Subscription", "Writer")}

    def refresh(self):
        if self.enforce_limits:
            self.usage = measure(self.records())

    def mailbox(self, client) -> Mailbox:
        if client not in self.mailboxes:
            if self.enforce_limits:
                self.quotas.mailbox(self, client)
            self.mailboxes[client] = Mailbox(self, client)
        return self.mailboxes[client]

    def submit(self, client, rid, op, fields=(), args=(), target="", send=None, lease=0,
               existing=True, _internal=False):
        """Run one request. Returns [(send, payload)] for the caller to await."""
        self.last_used = time.monotonic()
        if (client, rid) in self.routes:
            payload = {"id": rid, "status": "error: request id is already pending", "tuple": []}
            return [(send, payload)] if send is not None else []
        try:
            lease = checked_lease(lease, op)
            now = checked_time(self.clock(), lease)
        except WireError as exc:
            payload = {"id": rid, "status": "error: " + str(exc), "tuple": []}
            return [(send, payload)] if send is not None else []
        reason = self.engine.failure or ("space is retiring" if self.retiring else None) or (validate_eval(fields, args) if op == "eval" else None)
        if reason:
            payload = {"id": rid, "status": "error: " + reason, "tuple": []}
            return [(send, payload)] if send is not None else []
        reservation = None
        try:
            if self.enforce_limits and not _internal:
                reservation = self.quotas.reserve(self, client, rid, op, fields, args,
                                                   existing=existing, target=target, lease=lease)
        except (Limited, ValueError, TypeError) as exc:
            self.quotas.log(self, client, rid, str(exc))
            payload = {"id": rid, "status": "error: " + str(exc), "tuple": []}
            return [(send, payload)] if send is not None else []
        if send is not None:
            self.routes[(client, rid)] = send
        try:
            slots = {"seq": next(self.seq), "client": client, "rid": rid, "op": op,
                     "fields": list(fields), "args": [list(a) for a in args], "target": target,
                     "now": now, "lease": lease, "existing": bool(existing)}
            res = self.engine.hook("request", [("Request", slots)])
            self._check_hook_outcome(res)           # never report success for a partial run
            self.quotas.release(reservation)
            reservation = None
            self.refresh()
            if self.enforce_limits:
                for owner in self.usage["owners"] or ("open",):
                    self.quotas.check(self, owner, {}, validate=True)
            return self.deliveries(res.outputs)
        except Exception as exc:
            return self._fault(exc)
        finally:
            self.quotas.release(reservation)
            self.refresh()

    def cancel(self, client, target):
        """Withdraw a disconnected/timed-out operation under a fresh ID, never reusing a public one.
        It is internal cleanup, so it releases capacity even when public admission is full."""
        self.routes.pop((client, target), None)
        rid = uuid.uuid4().hex
        while (client, rid) in self.routes:
            rid = uuid.uuid4().hex
        return self.submit(client, rid, "cancel", target=target, _internal=True)

    def tick(self):
        """Let time pass for the leases; a no-op while nobody is subscribed."""
        if self.engine.failure or not self.engine.facts("Subscription"):
            return []
        try:
            res = self.engine.hook("tick", [("Tick", {"now": self.clock()})])
            return self._complete_hook(res)
        except Exception as exc:
            return self._fault(exc)
        finally:
            self.refresh()

    def _check_hook_outcome(self, result):
        run = result.run
        if run.budget_hit or run.halted is not None or not run.quiescent:
            reason = "rule budget exhausted" if run.budget_hit else "execution halted or incomplete"
            raise PredRuntimeError(reason + "; partial state requires administrative reconciliation")

    def _complete_hook(self, result):
        self._check_hook_outcome(result)
        return self.deliveries(result.outputs)

    def _audit_fault(self):
        # Shutdown interrupts in-flight commands; their trailing exceptions are
        # not new execution faults. Real failures are recorded when first observed.
        if not getattr(self, "retiring", False) and not getattr(self, "_audited_fault", False):
            self.quotas.audit.emit("space_fault", reason="execution_failed", outcome="failure", space=self.name)
            self._audited_fault = True

    def _fault(self, exc, *, audit=True):
        if audit:
            self._audit_fault()
        self.engine.failure = self.engine.failure or f"{type(exc).__name__}: {exc}"
        self.engine._pending.clear()
        routes, self.routes = self.routes, {}
        return [(send, {"id": rid, "status": "error: space faulted: " + self.engine.failure,
                        "tuple": []}) for (_client, rid), send in routes.items()]

    def recover(self, tuples, *, actor="administrator", correlation=None):
        with self.quotas.audit.recovery(self.name, actor=actor, correlation=correlation):
            self._recover(tuples)
            self._audited_fault = False

    def _recover(self, tuples):
        """Administrative recovery from explicitly reconciled Tuple slot dictionaries.

        Preserve claims and subscriptions. Pending operations already received errors;
        their Waiting facts are not restored. Build completely before swapping engines.
        """
        if not self.engine.failure:
            raise ValueError("recovery requires a faulted space")
        options = {"watch": self.engine.watch, "judge_backend": self.engine.judge_backend}
        if hasattr(self.engine, "trace_limit"):
            options["trace_limit"] = self.engine.trace_limit
        replacement = Engine(self.engine.p, **options)
        for name in ("Writer", "Subscription"):
            for fact in self.engine.facts(name):
                replacement.assert_fact(name, dict(fact.slots))
        maximum = next(self.seq)
        for slots in tuples:
            replacement.assert_fact("Tuple", slots)
            maximum = max(maximum, slots["seq"] + 1)
        result = replacement.run()
        if result.budget_hit or result.halted is not None or not result.quiescent:
            raise PredRuntimeError("recovery did not reach quiescence; original space remains faulted")
        self.engine = replacement
        self.seq = itertools.count(maximum)
        self.refresh()

    def deliveries(self, outputs):
        """Replies first, then notifications, so a subscriber hears "ok" before the
        tuples its subscription delivers."""
        out, notes = [], []
        for v in outputs:
            if v.template == "Reply":
                payload = {"id": v.rid, "status": v.status, "tuple": from_fields(v.fields)}
                send = self.routes.pop((v.client, v.rid), None)
                if send is not None:
                    out.append((send, payload))
            elif v.template == "Notify":
                notes.append((v.client, {"event": v.sub, "kind": v.kind,
                                         "tuple": from_fields(v.fields), "seq": v.seq}))
            self.engine.retract(v)
        for client, payload in notes:
            box = self.mailbox(client)
            if box.push is not None:
                out.append((box.push, payload))
            else:
                box.append(payload)
        return out

    def subscriptions(self):
        return sorted((s.sub, s.expires) for s in self.engine.facts("Subscription"))

    def prune(self):
        """Forget mailboxes nobody can need: empty, unconnected, no live subscription."""
        live = {s.client for s in self.engine.facts("Subscription")}
        for client in [c for c, b in self.mailboxes.items()
                       if not b.items and not b.missed and not b.waiters and b.push is None and c not in live]:
            del self.mailboxes[client]

    def idle(self):
        """Holds nothing and nobody is using it: safe to drop."""
        return (not self.engine.failure and not self.connections and not self.routes
                and not any(b.items or b.missed or b.waiters for b in self.mailboxes.values())
                and not self.engine.facts("Tuple") and not self.engine.facts("Waiting")
                and not self.engine.facts("Subscription") and not self.engine.facts("Writer"))

    def tuples(self):
        return [from_fields(t.fields) for t in sorted(self.engine.facts("Tuple"), key=lambda t: t.seq)]

    def waiting(self):
        return [(w.client, w.rid, w.op) for w in self.engine.facts("Waiting")]


class Spaces:
    """The spaces, created on first use; one engine each. A space that holds nothing and
    has not been used for `idle_ttl` seconds is dropped (there is no persistence, so a
    space with tuples or subscriptions is always kept)."""

    def __init__(self, program, idle_ttl=300.0, *, limits=None, audit=None):
        self.program, self.idle_ttl = program, idle_ttl
        self.quotas = Quotas(limits, audit=audit)
        self.by_name: dict[str, Space] = {}
        self.services: dict[str, SpaceService] = {}

    def get(self, name) -> Space:
        if name not in self.by_name:
            if len(self.by_name) >= self.quotas.limits.spaces:
                raise Limited("space count quota exceeded")
            self.by_name[name] = Space(self.program, quotas=self.quotas, name=name)
        return self.by_name[name]

    def service(self, name) -> SpaceService:
        backend = self.get(name)
        if name not in self.services:
            self.services[name] = SpaceAdapter(backend)
        return self.services[name]

    def __iter__(self):
        return iter(list(self.by_name.values()))

    def prune(self):
        now = time.monotonic()
        for name, sp in list(self.by_name.items()):
            if sp.idle() and now - sp.last_used > self.idle_ttl:
                del self.by_name[name]
                self.quotas.spaces.pop(name, None)
                self.services.pop(name, None)

    async def aprune(self):
        for name in list(self.by_name):
            service = self.service(name)
            if service.idle() and time.monotonic() - service.last_used > self.idle_ttl:
                await deliver((await service.close()).deliveries)
                self.by_name.pop(name, None)
                self.quotas.spaces.pop(name, None)
                self.services.pop(name, None)

    async def aclose(self):
        async def close(name):
            await deliver((await self.service(name).close()).deliveries)
        await asyncio.gather(*(close(name) for name in list(self.by_name)))


async def deliver(pairs):
    for send, payload in pairs:
        try:
            await send(payload)
        except (ConnectionError, RuntimeError):
            pass                                    # the receiver went away



def parse(body):
    """A JSON request -> the keyword arguments of Space.submit (besides client/rid/send)."""
    values = body.get("tuple", body.get("pattern", []))
    fields, args = to_fields(values)
    lease = checked_lease(body.get("lease", 0), body.get("op"))
    return {"op": body.get("op"), "fields": fields, "args": args,
            "target": str(body.get("target", "")), "lease": lease,
            "existing": bool(body.get("existing", True))}


def error(cls, message, **kw):
    return cls(text=json.dumps({"status": f"error: {message}"}), content_type="application/json", **kw)


def make_app(spaces: Spaces, keys: KeyTable | None = None, tick_interval=0.1, *,
             allowed_origins=(), ticket_ttl=30, ticket_capacity=1000,
             tickets_per_key=32, ws_session_ttl=3600, public_origin=None) -> web.Application:
    if public_origin is not None:
        from .deployment import https_origin
        public_origin = https_origin(public_origin)
    audit = spaces.quotas.audit
    if keys is not None:
        keys.audit = audit
    ingress, active = deque(), 0

    @web.middleware
    async def correlated(request, handler):
        correlation = uuid.uuid4().hex
        request[AUDIT_KEY] = correlation
        token = audit_context.set({"correlation": correlation, "actor": "unknown", "space": "unknown"})
        try:
            try:
                response = await handler(request)
            except web.HTTPException as exc:
                exc.headers["X-Request-ID"] = correlation
                raise
            if not response.prepared:
                response.headers["X-Request-ID"] = correlation
            return response
        finally:
            audit_context.reset(token)

    @web.middleware
    async def ingress_budget(request, handler):
        nonlocal active
        limits, now = spaces.quotas.limits, spaces.quotas.clock()
        while ingress and ingress[0] <= now - 1:
            ingress.popleft()
        if active >= limits.global_limits["connections"] or len(ingress) >= limits.rate_global:
            spaces.quotas.log("ingress", "open", "ingress", "global ingress quota exceeded")
            raise error(web.HTTPTooManyRequests, "global ingress quota exceeded")
        ingress.append(now)
        active += 1
        try:
            return await handler(request)
        except web.HTTPRequestEntityTooLarge:
            raise error(web.HTTPRequestEntityTooLarge, "request body quota exceeded",
                        max_size=limits.request_bytes + 1024)
        finally:
            active -= 1

    app = web.Application(client_max_size=spaces.quotas.limits.request_bytes + 1024,
                          middlewares=[correlated, ingress_budget])
    tickets = Tickets(ttl=ticket_ttl, capacity=ticket_capacity, per_key=tickets_per_key)
    allowed_origins = frozenset(allowed_origins)
    if not math.isfinite(ws_session_ttl) or not 0 < ws_session_ttl <= 86400:
        raise ValueError("WebSocket session lifetime must be in (0, 86400] seconds")
    sockets, closing = {}, {}                      # open sockets with their credentials; closes in progress
    commands = set()
    socket_audit = {}                               # bounded by admitted live connections

    def session_closed(sock, identity, reason):
        details = socket_audit.pop(sock, None)
        if details is not None:
            name, correlation = details
            audit.emit("session_closed", reason=reason, outcome="denied",
                       actor=identity[1].name if identity else "unknown", space=name,
                       correlation=correlation)

    async def submitted(space, client, rid, **kwargs):
        # A disconnected HTTP/WebSocket peer does not cancel an already admitted
        # native command and turn a routine disconnect into a shared-space fault.
        task = asyncio.create_task(space.submit(client, rid, **kwargs))
        commands.add(task)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                await deliver((await task).deliveries)
            finally:
                await deliver((await space.cancel(client, rid)).deliveries)
            raise
        finally:
            commands.discard(task)

    def current(identity):
        return identity is None or keys.by_digest.get(identity[0]) == identity[1]

    async def close_socket(sock, transport, code=1008, message=b"credentials expired or revoked"):
        try:
            await asyncio.wait_for(sock.close(code=code, message=message),
                                   min(1, spaces.quotas.limits.close_timeout))
        except (asyncio.TimeoutError, OSError, RuntimeError):
            pass
        finally:
            if transport is not None:
                transport.close()

    def schedule_close(sock, transport, code=1008, message=b"credentials expired or revoked"):
        if sock not in closing:
            task = asyncio.create_task(close_socket(sock, transport, code, message))
            closing[sock] = task
            task.add_done_callback(lambda done: closing.pop(sock, None))

    async def ticker(_app):
        async def loop():
            while True:
                await asyncio.sleep(tick_interval)
                tickets.prune()
                audit.flush()
                for sock, (identity, deadline, transport) in list(sockets.items()):
                    if (not current(identity) or time.monotonic() >= deadline) and sock not in closing:
                        session_closed(sock, identity, "revoked" if not current(identity) else "expired")
                        schedule_close(sock, transport)
                for name in list(spaces.by_name):
                    space = spaces.service(name)
                    await deliver((await space.tick()).deliveries)
                    space.prune()
                await spaces.aprune()
        task = asyncio.create_task(loop())
        yield
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        for sock, (_identity, _deadline, transport) in list(sockets.items()):
            if sock not in closing:
                schedule_close(sock, transport)
        await asyncio.gather(*closing.values(), return_exceptions=True)
        await spaces.aclose()
        await asyncio.gather(*commands, return_exceptions=True)

    app.cleanup_ctx.append(ticker)

    async def shutdown(_app):
        for sock, (_identity, _deadline, transport) in list(sockets.items()):
            schedule_close(sock, transport)
        await asyncio.gather(*closing.values(), return_exceptions=True)
        await spaces.aclose()

    app.on_shutdown.append(shutdown)

    def name_of(request):
        name = request.match_info.get("space", "default")
        if not SPACE_NAME.fullmatch(name):
            raise error(web.HTTPNotFound, "bad space name")
        return name

    def origin_of(request, *, required=False):
        origin = request.headers.get("Origin")
        expected = public_origin or f"{request.scheme}://{request.host}"
        if (required and not origin) or (origin is not None and origin != expected and origin not in allowed_origins):
            audit.emit("authorization", reason="origin_denied", outcome="denied", actor="unknown", space="unknown")
            raise error(web.HTTPForbidden, "browser origin is not allowed")
        return origin

    def cookie_name(client):
        return "linda_ws_" + digest(client)[:16]

    def resolve(request: web.Request, client: str | None, *, websocket=False, allocate=True):
        """-> (space, client): the space the path names, if the caller's key grants it,
        and the caller's client name scoped by the key holder ("alice:obs")."""
        name = name_of(request)
        if "access_token" in request.query:
            audit.emit("authentication", reason="url_credentials", outcome="failure", actor="unknown", space="unknown")
            raise error(web.HTTPBadRequest, "URL credentials are unsupported; use Authorization or a handshake ticket")
        client = client or request.headers.get("X-Linda-Client") or f"anon-{uuid.uuid4().hex[:8]}"
        try:
            valid_client = isinstance(client, str) and len(client.encode("utf-8")) <= RAW_CLIENT_BYTES
        except UnicodeEncodeError:
            valid_client = False
        if not valid_client:
            raise error(web.HTTPBadRequest, f"client identifiers must fit {RAW_CLIENT_BYTES} UTF-8 bytes")
        owner = ""
        identity = None
        if websocket:
            origin_of(request)
        if keys is not None:
            auth = request.headers.get("Authorization", "")
            key = auth[7:] if auth.startswith("Bearer ") else ""
            grant = keys.lookup(key)
            key_digest = digest(key) if grant else None
            cookie = None
            if websocket and not auth:
                cookie = request.cookies.get(cookie_name(client))
                ticket = tickets.take(cookie, keys=keys, space=name, client=client,
                                      origin=origin_of(request, required=bool(cookie)))
                grant = ticket.grant if ticket else None
                key_digest = ticket.key_digest if ticket else None
            if grant is None:
                if cookie:
                    audit.emit("ticket_rejected", reason="invalid_ticket", outcome="denied", actor="unknown", space="unknown")
                audit.emit("authentication", reason="invalid_credentials", outcome="failure", actor="unknown", space="unknown")
                raise error(web.HTTPUnauthorized, "a valid API key is required",
                            headers={"WWW-Authenticate": "Bearer"})
            if name not in grant.spaces:
                audit.emit("authorization", reason="space_denied", outcome="denied", actor=grant.name, space="unknown")
                raise error(web.HTTPForbidden, f"this key may not use space {name!r}")
            owner = grant.name
            audit_context.set({"correlation": request[AUDIT_KEY], "actor": owner, "space": name})
            audit.emit("authentication", reason="accepted", outcome="success")
            identity = (key_digest, grant)
        request[AUTH_KEY] = identity
        scoped = f"{owner}:{client}" if owner else client
        if not allocate:                              # a ticket request names the space and never creates it
            return name, scoped
        try:
            space = spaces.service(name)
            if space.retiring:
                raise Limited("space is retiring; retry the request")
        except Limited as exc:
            raise error(web.HTTPTooManyRequests, str(exc))
        return space, scoped

    def admit(space, client):
        try:
            space.connect(client)
        except Limited as exc:
            space.log(client, "connection", str(exc))
            raise error(web.HTTPTooManyRequests, str(exc))

    def mailbox(space, client):
        try:
            return space.mailbox(client)
        except Limited as exc:
            raise error(web.HTTPTooManyRequests, str(exc))

    async def body_of(request):
        try:
            body = await request.json() if request.can_read_body else {}
        except json.JSONDecodeError as e:
            raise error(web.HTTPBadRequest, e)
        if not isinstance(body, dict):
            raise error(web.HTTPBadRequest, "the body is a JSON object")
        return body

    async def events(request: web.Request):
        """Long-poll for notifications: returns as soon as there is at least one."""
        body = await body_of(request)
        if not (body.get("client") or request.headers.get("X-Linda-Client")):
            raise error(web.HTTPBadRequest, "name the client")
        space, client = resolve(request, str(body.get("client", "")))
        try:
            timeout = checked_timeout(body.get("timeout", 30))
        except WireError as e:
            raise error(web.HTTPBadRequest, e)
        box = mailbox(space, client)
        admit(space, client)
        try:
            return web.json_response({"status": "ok", "events": await box.poll(timeout)})
        finally:
            space.disconnect(client)

    async def ws_ticket(request):
        if keys is None:
            raise error(web.HTTPNotFound, "handshake tickets require a key table")
        origin = origin_of(request, required=True)
        body = await body_of(request)
        client = body.get("client")
        if not isinstance(client, str) or not HOLDER_NAME.fullmatch(client):
            raise error(web.HTTPBadRequest, f"ticket client must be a plain name of 1 to {TICKET_CLIENT_MAX} characters")
        name, _scoped_client = resolve(request, client, allocate=False)
        key_digest, grant = request[AUTH_KEY]
        try:
            value = tickets.issue(key_digest, grant, name, client, origin)
        except ValueError:
            audit.emit("ticket_rejected", reason="capacity", outcome="denied")
            raise error(web.HTTPTooManyRequests, "handshake ticket capacity exceeded")
        response = web.json_response({"client": client, "expires_in": tickets.ttl})
        response.headers["Cache-Control"] = "no-store"
        response.set_cookie(cookie_name(client), value, path=request.path.removesuffix("-ticket"),
                            secure=True, httponly=True, samesite="Strict", max_age=int(tickets.ttl))
        return response

    async def rest(request: web.Request):
        op = request.match_info["op"]
        if op not in OPS:
            raise web.HTTPNotFound(text=f"unknown operation {op}")
        body = await body_of(request)
        space, client = resolve(request, str(body.get("client", "")))
        try:
            body["op"] = op
            req = parse(body)
            timeout = checked_timeout(body.get("timeout", 30))
        except (WireError, TypeError, ValueError) as e:
            raise error(web.HTTPBadRequest, e)
        rid = str(body.get("rid") or uuid.uuid4().hex)
        fut = asyncio.get_running_loop().create_future()

        async def send(payload):
            if not fut.done():
                fut.set_result(payload)

        expires = time.monotonic() + timeout
        admit(space, client)
        try:
            await deliver((await submitted(space, client, rid, send=send, **req)).deliveries)
            try:
                return web.json_response(await asyncio.wait_for(asyncio.shield(fut), max(0, expires - time.monotonic())))
            except (asyncio.TimeoutError, asyncio.CancelledError) as e:
                # withdraw the blocked request; if the answer won the race, return it
                await deliver((await space.cancel(client, rid)).deliveries)
                if fut.done():
                    return web.json_response(fut.result())
                if isinstance(e, asyncio.CancelledError):
                    raise
                return web.json_response({"id": rid, "status": "timeout", "tuple": []})
        finally:
            space.disconnect(client)

    async def ws(request: web.Request):
        raw_client = request.query.get("client")
        space, client = resolve(request, raw_client, websocket=True)   # refuse before upgrading
        sock = web.WebSocketResponse(heartbeat=30, max_msg_size=spaces.quotas.limits.request_bytes + 1024)
        if raw_client:
            sock.del_cookie(cookie_name(raw_client), path=request.path)
        box = mailbox(space, client)
        admit(space, client)
        try:
            sock.headers["X-Request-ID"] = request[AUDIT_KEY]
            await sock.prepare(request)
        except BaseException:
            space.disconnect(client)
            raise
        identity = request[AUTH_KEY]
        deadline = time.monotonic() + ws_session_ttl
        sockets[sock] = (identity, deadline, request.transport)
        socket_audit[sock] = (space.name, request[AUDIT_KEY])
        mine: dict[str, object] = {}                 # accepted ID -> owning sender

        def missed(count):
            box.missed = min(box.missed + count, (1 << 63) - 1)
            box.ready.set()

        def failed():
            schedule_close(sock, request.transport, 1013, b"delivery unavailable; reconcile before retry")

        outbound = Outbound(sock, spaces.quotas.limits, failed, missed)
        push = outbound.send

        def sender(rid):
            async def send(payload):
                if mine.get(rid) is send:
                    mine.pop(rid)
                await outbound.send(payload)
            return send

        box.push = push
        try:
            await deliver([(push, p) for p in box.take()]) # what arrived while disconnected
            async for msg in sock:
                if not current(identity) or time.monotonic() >= deadline:
                    session_closed(sock, identity, "revoked" if not current(identity) else "expired")
                    await sock.close(code=1008, message=b"credentials revoked")
                    break
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    body = json.loads(msg.data)
                    req = parse(body)
                    rid = str(body["id"])
                except (WireError, json.JSONDecodeError, KeyError, AttributeError, TypeError, ValueError) as e:
                    await outbound.send({"id": None, "status": f"error: {e}"})
                    continue
                if req["op"] not in OPS:
                    await outbound.send({"id": rid, "status": f"error: unknown operation {req['op']}"})
                    continue
                if space.pending(client, rid):
                    await outbound.send({"id": rid, "status": "error: request id is already pending", "tuple": []})
                    continue
                send = sender(rid)
                mine[rid] = send
                await deliver((await submitted(space, client, rid, send=send, **req)).deliveries)
        finally:
            sockets.pop(sock, None)
            socket_audit.pop(sock, None)
            try:
                # Record unsent notifications while push still pins this mailbox.
                await outbound.aclose()
            finally:
                if box.push is push:                # preserve a newer connection's owner
                    box.push = None
                try:
                    for rid, send in list(mine.items()):
                        if space.owns_route(client, rid, send):
                            await deliver((await space.cancel(client, rid)).deliveries)
                finally:
                    space.disconnect(client)
        return sock

    async def tuples(request):
        space, client = resolve(request, None)
        admit(space, client)
        try:
            projected = sum(space.usage["totals"][name] for name in
                            ("tuple_bytes", "wait_bytes", "subscription_bytes")) + 512
            if projected > spaces.quotas.limits.delivery_bytes:
                raise error(web.HTTPTooManyRequests,
                            "inspection exceeds delivery quota; use tuple-pattern reads or local administrative inspection")
            view = space.inspect()
            return web.json_response({"tuples": view.tuples, "waiting": view.waiting,
                                      "subscriptions": view.subscriptions})
        finally:
            space.disconnect(client)

    async def health(_request):
        return web.json_response({"status": "ok"})

    for prefix in ("/v1", "/v1/s/{space}"):
        app.router.add_post(prefix + "/ws-ticket", ws_ticket)
        app.router.add_post(prefix + "/events", events)       # before the catch-all
        app.router.add_post(prefix + "/{op}", rest)
        app.router.add_get(prefix + "/ws", ws)
        app.router.add_get(prefix + "/tuples", tuples)
    app.router.add_get("/v1/health", health)
    app[SPACES_KEY] = spaces
    return app


class BoundedRunner(web.AppRunner):
    """Cap live transports, including idle sockets and response backpressure.

    The runner hook is checked against the committed aiohttp version by network
    regression tests; request-handler counters alone miss these connections.
    """
    __slots__ = ("connection_limit",)

    def __init__(self, app, connection_limit, **kwargs):
        self.connection_limit = connection_limit
        super().__init__(app, **kwargs)

    async def _make_server(self):
        server = await super()._make_server()
        accepted = server.connection_made
        def connection_made(handler, transport):
            if len(server.connections) >= self.connection_limit:
                transport.close()
            else:
                accepted(handler, transport)
        server.connection_made = connection_made
        return server


async def start(host="127.0.0.1", port=0, cert=None, key=None, program=None, tick_interval=0.1,
                keys=None, idle_ttl=300.0, *, limits=None,
                profile="development", trusted_proxy=False, public_origin=None, audit=None, **auth_options):
    """Start a server; returns (runner, base_url, spaces). Used by tests and demos.
    `keys` is a KeyTable or the path of a key file; None leaves the server open."""
    if isinstance(keys, str):
        keys = KeyTable.load(keys)
    from .deployment import validate
    limits = validate(profile, host=host, cert=cert, key=key, keys=keys,
                      limits=limits, trusted_proxy=trusted_proxy, public_origin=public_origin,
                      allowed_origins=auth_options.get("allowed_origins", ()))
    ctx = None
    if cert:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, key)
    spaces = Spaces(program or load_space_program(), idle_ttl, limits=limits,
                    audit=audit or (keys.audit if keys is not None else None))
    app = make_app(spaces, keys, tick_interval, public_origin=public_origin, **auth_options)
    runner = BoundedRunner(app, spaces.quotas.limits.global_limits["connections"],
                           access_log_class=SafeAccessLogger, keepalive_timeout=15, handler_cancellation=True)
    await runner.setup()
    site = web.TCPSite(runner, host, port, ssl_context=ctx)
    await site.start()
    actual = site._server.sockets[0].getsockname()[1]
    scheme = "https" if ctx else "http"
    return runner, f"{scheme}://{host}:{actual}", spaces


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m linda serve", description="Linda tuple-space server (.pred)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--cert")
    ap.add_argument("--key")
    ap.add_argument("--keys", help="key table (python -m linda keys); without one the server is open")
    ap.add_argument("--profile", choices=("development", "production"), default="development",
                    help="production validates authentication, quotas, and TLS before binding")
    ap.add_argument("--trusted-proxy", action="store_true",
                    help="TLS terminates at an explicitly trusted proxy on this loopback listener")
    ap.add_argument("--public-origin", help="canonical HTTPS browser origin (required with --trusted-proxy)")
    a = ap.parse_args(argv)

    async def serve():
        runner, url, _ = await start(a.host, a.port, a.cert, a.key, keys=a.keys,
                                     profile=a.profile, trusted_proxy=a.trusted_proxy,
                                     public_origin=a.public_origin)
        print(f"linda server listening on {url}" + ("" if a.keys else " (open: no key table)"), flush=True)
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
