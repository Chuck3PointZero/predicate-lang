# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Wire format: JSON values <-> the (kind, text) fields the .pred programs use.

On the wire a tuple is a JSON array of plain values:
    ["task", 3, 4.5, true]
A formal (pattern only) is {"?": kind} with kind int | str | float | bool | any:
    ["task", {"?": "int"}]
An eval field (eval only) names a server function and its arguments:
    ["fib", 30, {"eval": "fib", "args": [30]}]
"""
from __future__ import annotations

KINDS = ("int", "str", "float", "bool")


class WireError(ValueError):
    pass


def to_field(v) -> tuple[tuple[str, str], tuple]:
    """One JSON value -> ((kind, text), eval-args)."""
    if isinstance(v, bool):
        return ("bool", "true" if v else "false"), ()
    if isinstance(v, int):
        return ("int", str(v)), ()
    if isinstance(v, float):
        return ("float", repr(v)), ()
    if isinstance(v, str):
        return ("str", v), ()
    if isinstance(v, dict) and set(v) == {"?"}:
        kind = v["?"]
        if kind not in KINDS + ("any",):
            raise WireError(f"unknown formal kind {kind!r}")
        return ("?" + kind, ""), ()
    if isinstance(v, dict) and "eval" in v and set(v) <= {"eval", "args"}:
        args = tuple(to_field(a)[0] for a in v.get("args", []))
        return ("eval", str(v["eval"])), args
    raise WireError(f"not a tuple field: {v!r}")


def to_fields(values) -> tuple[list, list]:
    if not isinstance(values, list):
        raise WireError("a tuple or pattern is a JSON array")
    pairs = [to_field(v) for v in values]
    return [p[0] for p in pairs], [list(p[1]) for p in pairs]


def from_field(f) -> object:
    kind, text = f
    if kind == "int":
        return int(text)
    if kind == "float":
        return float(text)
    if kind == "bool":
        return text == "true"
    if kind == "str":
        return text
    if kind.startswith("?"):
        return {"?": kind[1:]}
    if kind == "eval":
        return {"eval": text}
    return {kind: text}


def from_fields(fields, args=None) -> list:
    out = []
    for i, f in enumerate(fields):
        v = from_field(f)
        if f[0] == "eval":
            v = {"eval": f[1], "args": [from_field(a) for a in (args[i] if args else [])]}
        out.append(v)
    return out
