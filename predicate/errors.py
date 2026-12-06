# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Diagnostics (spec §14.3)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Span:
    file: str
    line: int
    col: int
    length: int = 1

    def __str__(self):
        return f"{self.file}:{self.line}:{self.col}"


@dataclass
class Diagnostic:
    code: str
    message: str
    span: Span | None
    severity: str = "error"          # error | warning
    notes: list[str] = field(default_factory=list)
    help: str | None = None

    def render(self, sources: dict[str, str] | None = None) -> str:
        out = [f"{self.severity}[{self.code}]: {self.message}"]
        if self.span:
            out.append(f"  --> {self.span}")
            src = (sources or {}).get(self.span.file)
            if src:
                lines = src.splitlines()
                if 0 < self.span.line <= len(lines):
                    num = str(self.span.line)
                    pad = " " * len(num)
                    out.append(f"{pad} |")
                    out.append(f"{num} | {lines[self.span.line - 1]}")
                    out.append(f"{pad} | {' ' * (self.span.col - 1)}{'^' * max(1, self.span.length)}")
        for n in self.notes:
            out.append(f"   = note: {n}")
        if self.help:
            out.append(f"   = help: {self.help}")
        return "\n".join(out)


class PredError(Exception):
    """A single fatal diagnostic (used by the lexer and parser)."""

    def __init__(self, code, message, span=None, help=None):
        super().__init__(message)
        self.diag = Diagnostic(code, message, span, help=help)


class CheckFailed(Exception):
    def __init__(self, diags: list[Diagnostic]):
        super().__init__(f"{len(diags)} error(s)")
        self.diags = diags
