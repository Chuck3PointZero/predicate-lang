# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Bounded, ordered WebSocket output; network waits never run in the space ticker."""
import asyncio
from collections import deque
import json


def notification_loss(payload):
    """Keep the represented loss when an existing resync control cannot be sent."""
    if "event" not in payload:
        return 0
    missed = payload.get("missed")
    if payload.get("kind") == "overflow" and payload["event"] is None and type(missed) is int and missed > 0:
        return min(missed, (1 << 63) - 1)
    return 1


class Outbound:
    """Own one writer task and count queued *and in-flight* serialized bytes.

    On overflow/send failure the connection is closed. Replies may already have
    committed: callers must reconcile instead of automatically retrying writes.
    Undelivered notifications become the mailbox's resync control record.
    """
    def __init__(self, sock, limits, failed, missed):
        self.sock, self.limits = sock, limits
        self.failed, self.missed = failed, missed
        self.items = deque()
        self.messages = self.bytes = 0
        self.ready = asyncio.Event()
        self.closed = False
        self.task = asyncio.create_task(self._write())

    async def send(self, payload):
        if self.closed:
            lost = notification_loss(payload)
            if lost:
                self.missed(lost)
            return
        text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        length = len(text.encode("utf-8"))
        if (self.messages + 1 > self.limits.outbound_messages or
                self.bytes + length > self.limits.outbound_bytes):
            self._fail(extra=payload)
            return
        self.items.append((text, length, notification_loss(payload)))
        self.messages += 1
        self.bytes += length
        self.ready.set()

    def _fail(self, extra=None, *, notify=True):
        if self.closed:
            return
        self.closed = True
        lost = sum(item[2] for item in self.items)
        if extra is not None:
            lost += notification_loss(extra)
        if lost:
            self.missed(lost)
        self.items.clear()
        self.messages = self.bytes = 0
        self.ready.set()
        if notify:
            self.failed()

    async def _write(self):
        try:
            while not self.closed:
                await self.ready.wait()
                if self.closed:
                    break
                text, length, _notification = self.items[0]
                await asyncio.wait_for(self.sock.send_str(text), self.limits.send_timeout)
                if self.closed:
                    break
                self.items.popleft()
                self.messages -= 1
                self.bytes -= length
                if not self.items:
                    self.ready.clear()
        except asyncio.CancelledError:
            raise
        except Exception:
            self._fail()

    async def aclose(self):
        self._fail(notify=False)
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
