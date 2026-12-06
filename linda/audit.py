# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Bounded security event records; credentials and exception text are never fields."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import time
import uuid


context = ContextVar("linda_audit_context", default=None)
NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
CORRELATION = re.compile(r"[0-9a-f]{32}")
REASONS = {
    "authentication": {"accepted", "invalid_credentials", "url_credentials"},
    "authorization": {"space_denied", "origin_denied"},
    "ticket_rejected": {"invalid_ticket", "capacity"},
    "session_closed": {"expired", "revoked"},
    "grants_replaced": {"replaced", "invalid_grants"},
    "grant_revoked": {"revoked", "not_found"},
    "space_fault": {"execution_failed"},
    "administrative_recovery": {"requested", "completed", "failed"},
    "suppression": {"rate_limited", "sink_failed"},
}
OUTCOMES = {"success", "failure", "denied", "attempted", "observed"}
MAX_COUNT = (1 << 63) - 1


def name(value):
    return value if isinstance(value, str) and NAME.fullmatch(value) else "unknown"


class SecurityAudit:
    """One process-local budget, independent of attacker-chosen field cardinality.

    Sinks receive a fresh dict and must return promptly. Sink exceptions are retained
    as counts, never allowed to change authorization or expose exception strings.
    """
    def __init__(self, sink=None, *, per_second=100, clock=time.monotonic):
        if type(per_second) is not int or not 1 <= per_second <= 10000:
            raise ValueError("audit event budget must be between 1 and 10000 per second")
        self.sink = sink or self._log
        self.clock, self.per_second = clock, per_second
        self.window, self.count = clock(), 0
        self.suppressed = self.sink_failures = 0

    @staticmethod
    def _log(record):
        logging.getLogger("linda.security").info(json.dumps(record, ensure_ascii=True, separators=(",", ":")))

    def emit(self, event, *, reason, outcome, actor=None, space=None, subject="unknown", correlation=None):
        if event not in REASONS or reason not in REASONS[event] or outcome not in OUTCOMES:
            raise ValueError("unknown security audit event category")
        now = self.clock()
        if now - self.window >= 1:
            self.window, self.count = now, 0
        if self.count >= self.per_second:
            self.suppressed = min(MAX_COUNT, self.suppressed + 1)
            return
        self.count += 1
        current = context.get() or {}
        correlation = correlation or current.get("correlation")
        if not isinstance(correlation, str) or not CORRELATION.fullmatch(correlation):
            correlation = uuid.uuid4().hex
        record = {"version": 1, "event": event,
                  "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                  "actor": name(actor if actor is not None else current.get("actor")),
                  "space": name(space if space is not None else current.get("space")),
                  "subject": name(subject), "outcome": outcome, "reason": reason,
                  "correlation": correlation, "suppressed": self.suppressed,
                  "sink_failures": self.sink_failures}
        try:
            self.sink(record)
        except Exception:
            self.sink_failures = min(MAX_COUNT, self.sink_failures + 1)
        else:
            self.suppressed = self.sink_failures = 0

    def flush(self):
        """Expose suppression even if the burst ends and no later request arrives."""
        if (self.suppressed or self.sink_failures) and self.clock() - self.window >= 1:
            self.emit("suppression", reason="rate_limited" if self.suppressed else "sink_failed",
                      outcome="observed", actor="system", space="unknown")

    @contextmanager
    def recovery(self, space, *, actor="administrator", correlation=None):
        if not isinstance(correlation, str) or not CORRELATION.fullmatch(correlation):
            correlation = uuid.uuid4().hex
        fields = dict(actor=actor, space=space, correlation=correlation)
        self.emit("administrative_recovery", reason="requested", outcome="attempted", **fields)
        try:
            yield
        except BaseException:
            self.emit("administrative_recovery", reason="failed", outcome="failure", **fields)
            raise
        else:
            self.emit("administrative_recovery", reason="completed", outcome="success", **fields)
