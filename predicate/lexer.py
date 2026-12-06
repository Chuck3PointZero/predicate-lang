# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Lexer for the .pred language (spec §3)."""
from __future__ import annotations

from dataclasses import dataclass

from .errors import PredError, Span

OPS = ["==", "!=", "<=", ">=", "=>", "->", "..", "<", ">", "=", "+", "-", "*", "/", "%",
       "(", ")", "[", "]", "{", "}", ",", ":", ".", "&", "@", "?"]

DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


@dataclass
class Token:
    kind: str          # IDENT INT FLOAT DURATION STRING OP NL EOF
    value: object
    span: Span
    skind: str = ""    # string kind: "" | "r" | "g" | "re"

    def is_op(self, *ops):
        return self.kind == "OP" and self.value in ops

    def is_kw(self, *words):
        return self.kind == "IDENT" and self.value in words

    def __repr__(self):
        return f"{self.kind}({self.value!r})@{self.span.line}:{self.span.col}"


def lex(src: str, file: str) -> tuple[list[Token], dict[int, str]]:
    """Return tokens and a map of line -> doc comment text."""
    toks: list[Token] = []
    docs: dict[int, str] = {}
    i, line, col = 0, 1, 1
    depth = 0  # () and [] nesting; newlines inside are whitespace
    n = len(src)

    def span(l, c, ln=1):
        return Span(file, l, c, ln)

    while i < n:
        ch = src[i]
        if ch == "\n":
            if depth == 0:
                toks.append(Token("NL", "\n", span(line, col)))
            i += 1
            line += 1
            col = 1
            continue
        if ch in " \t\r":
            i += 1
            col += 1
            continue
        if ch == "#":
            j = src.find("\n", i)
            j = n if j < 0 else j
            text = src[i:j]
            if text.startswith("##"):
                docs[line] = text[2:].strip()
            col += j - i
            i = j
            continue
        if ch == ";":
            if depth == 0:
                toks.append(Token("NL", ";", span(line, col)))
            i += 1
            col += 1
            continue
        # strings, with optional r / g / re prefix
        prefix = ""
        if ch in "rg" and i + 1 < n and src[i + 1] == '"':
            prefix = ch
        elif src.startswith('re"', i):
            prefix = "re"
        if ch == '"' or prefix:
            start_line, start_col = line, col
            i += len(prefix) + 1
            col += len(prefix) + 1
            buf = []
            while True:
                if i >= n or src[i] == "\n":
                    raise PredError("P0101", "unterminated string", span(start_line, start_col))
                c = src[i]
                if c == '"':
                    i += 1
                    col += 1
                    break
                if c == "\\" and prefix != "r" and i + 1 < n:
                    # keep escapes for the parser (interpolation needs to see \{)
                    buf.append(src[i:i + 2])
                    i += 2
                    col += 2
                    continue
                buf.append(c)
                i += 1
                col += 1
            toks.append(Token("STRING", "".join(buf), span(start_line, start_col, col - start_col),
                              skind=prefix))
            continue
        if ch.isdigit():
            j = i
            while j < n and src[j].isdigit():
                j += 1
            is_float = False
            if j + 1 < n and src[j] == "." and src[j + 1].isdigit():
                is_float = True
                j += 1
                while j < n and src[j].isdigit():
                    j += 1
            text = src[i:j]
            if (not is_float and j < n and src[j] in DURATION_UNITS
                    and not (j + 1 < n and (src[j + 1].isalnum() or src[j + 1] == "_"))):
                toks.append(Token("DURATION", int(text) * DURATION_UNITS[src[j]], span(line, col)))
                j += 1
            elif is_float:
                toks.append(Token("FLOAT", float(text), span(line, col)))
            else:
                toks.append(Token("INT", int(text), span(line, col)))
            col += j - i
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            toks.append(Token("IDENT", src[i:j], span(line, col, j - i)))
            col += j - i
            i = j
            continue
        for op in OPS:
            if src.startswith(op, i):
                if op in "([":
                    depth += 1
                elif op in ")]":
                    depth = max(0, depth - 1)
                toks.append(Token("OP", op, span(line, col, len(op))))
                i += len(op)
                col += len(op)
                break
        else:
            raise PredError("P0102", f"unexpected character {ch!r}", span(line, col))
    toks.append(Token("NL", "\n", span(line, col)))
    toks.append(Token("EOF", None, span(line, col)))
    return continue_lines(toks), docs


# A line that starts with one of these continues the previous line (spec §3.1).
# Excluded on purpose: `-` (unary minus), `not` (starts conditional elements), and
# `then` (starts a rule's then-block).
CONTINUE_OPS = {"+", "*", "/", "%", "==", "!=", "<", "<=", ">", ">="}
CONTINUE_WORDS = {"and", "or", "in", "under", "matches", "contains", "else"}


def continue_lines(toks: list[Token]) -> list[Token]:
    out: list[Token] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.kind == "NL" and t.value == "\n":
            j = i
            while j < len(toks) and toks[j].kind == "NL" and toks[j].value == "\n":
                j += 1
            nxt = toks[j] if j < len(toks) else None
            if out and nxt is not None and (
                    (nxt.kind == "OP" and nxt.value in CONTINUE_OPS) or
                    (nxt.kind == "IDENT" and nxt.value in CONTINUE_WORDS)):
                i = j
                continue
        out.append(t)
        i += 1
    return out
