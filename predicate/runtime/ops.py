# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Operators and built-in functions used by generated code (pure)."""
from __future__ import annotations

import inspect
import posixpath

from .values import Glob, PMap, Regex, Undefined, text


# Retain the generated-code name; all slot access paths share this contract.
from .values import normalize as coerce


def present(value):
    if value is None:
        raise Undefined("operand is none")
    return value


def _path(p) -> str:
    # Path operators use lexical POSIX normalization. Filesystem authorization
    # must additionally resolve resources at the trusted tool boundary.
    raw = str(p)
    normalized = posixpath.normpath(raw)
    if raw.endswith("/") and normalized != "/":
        normalized += "/"
    return normalized


def under(p, prefix) -> bool:
    p, prefix = _path(p), _path(prefix)
    if prefix.endswith("/"):
        return p.startswith(prefix)
    return p == prefix or p.startswith(prefix + "/")


def matches(x, pattern) -> bool:
    if isinstance(pattern, Regex):
        return pattern.regex().fullmatch(str(x)) is not None
    g = pattern if isinstance(pattern, Glob) else Glob(pattern)
    return g.regex().fullmatch(str(x)) is not None


def member(x, xs) -> bool:
    if xs is None:
        raise Undefined("membership test on none")
    return x in xs


def capture(pattern, s, group):
    rx = pattern.regex() if isinstance(pattern, (Regex, Glob)) else Regex(pattern).regex()
    m = rx.fullmatch(str(s))
    if m is None:
        raise Undefined(f"{s!r} does not match {pattern!r}")
    try:
        return m.group(group)
    except (IndexError, KeyError):
        raise Undefined(f"no group {group!r}") from None


def length(x) -> int:
    if x is None:
        raise Undefined("len(none)")
    return len(x)


def index(obj, key):
    if obj is None:
        raise Undefined("indexing none")
    try:
        return obj[key]
    except (KeyError, IndexError, TypeError):
        raise Undefined(f"no element {key!r}") from None


def field(obj, name):
    if obj is None:
        raise Undefined(f"field {name!r} of none")
    try:
        return getattr(obj, name)
    except AttributeError:
        raise Undefined(f"no field {name!r}") from None


def add(a, b):
    present(a)
    present(b)
    if isinstance(a, tuple) and isinstance(b, (list, tuple)):
        return a + tuple(b)
    return a + b


def div(a, b):
    present(a)
    present(b)
    if b == 0:
        raise Undefined("division by zero")
    if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool):
        return a // b
    return a / b


def mod(a, b):
    present(a)
    present(b)
    if b == 0:
        raise Undefined("modulo by zero")
    return a % b


def fmt(*parts) -> str:
    return "".join(p if isinstance(p, str) and not isinstance(p, (Glob, Regex)) else text(p)
                   for p in parts)


def pmin(*xs):
    xs = xs[0] if len(xs) == 1 and isinstance(xs[0], (list, tuple)) else xs
    if not xs:
        raise Undefined("min of empty list")
    return min(xs)


def pmax(*xs):
    xs = xs[0] if len(xs) == 1 and isinstance(xs[0], (list, tuple)) else xs
    if not xs:
        raise Undefined("max of empty list")
    return max(xs)


def psum(xs):
    return sum(xs)


def pabs(x):
    return abs(x)


def lower(s):
    return str(s).lower()


def upper(s):
    return str(s).upper()


def starts_with(s, p):
    return str(s).startswith(p)


def ends_with(s, p):
    return str(s).endswith(p)


def coalesce(x, y):
    return y if x is None else x


def defined(x):
    return x is not None


def sorted_(xs):
    return tuple(sorted(xs))


def reverse(xs):
    return tuple(reversed(xs))


def str_(x):
    return text(x)


def to_int(x):
    """int(x): parse a string (or truncate a number); undefined if it is not a number."""
    try:
        return int(x) if not isinstance(x, str) else int(x.strip())
    except (TypeError, ValueError):
        raise Undefined(f"not an integer: {x!r}") from None


def to_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        raise Undefined(f"not a number: {x!r}") from None


def split(s, sep):
    """split(s, sep): the pieces of `s` between occurrences of `sep`; [] for ""."""
    return tuple(s.split(sep)) if s else ()


def pjoin(xs, sep):
    """join(xs, sep): strings joined with `sep`."""
    return sep.join(text(x) for x in xs)


def prange(a, b=None):
    return tuple(range(a) if b is None else range(a, b))


def pslice(xs, a, b):
    return tuple(xs[a:b]) if isinstance(xs, tuple) else xs[a:b]


def fold(xs, init, fn):
    """fold(xs, init, (acc, x) => body): one pass over a finite list, so it terminates."""
    acc = init
    for x in xs:
        acc = fn(acc, x)
    return acc


def destructure(value, shape):
    """Flatten `value` along a tuple pattern shape (None = a single name). A length
    mismatch is an explicitly undefined language value."""
    if shape is None:
        return (value,)
    if not isinstance(value, (tuple, list)) or len(value) != len(shape):
        raise Undefined(f"cannot destructure {value!r} into {len(shape)} parts")
    out = ()
    for v, sh in zip(value, shape):
        out += destructure(v, sh)
    return out


# ---- terms: matching and substituting variables --------------------------------------------------
#
# A term is a string of `:`-separated tokens, such as "reach:CITY" or "leg:bus:HOME:STN". In a pattern, a
# token that starts with `?` and has a name after it (`?B`) is a variable; a lone `?` matches anything
# and binds nothing. Bindings are a map from variable name (without the `?`) to the token it stands for.

def _term_tokens(x, what):
    if not isinstance(x, str):
        raise Undefined(f"{what} is not a term: {x!r}")
    return x.split(":")


def term_match(pattern, term, bindings=None):
    """match(pattern, term[, bindings]): the bindings under which `pattern` equals `term`, extending
    `bindings` if given; undefined if they differ. A variable that is already bound must stand for the
    same token again. Matching is one way: `term` is taken literally."""
    if _is_nested(pattern) or _is_nested(term):
        out = {k: text(v) for k, v in (bindings or {}).items()}
        _match_node(_parse(pattern, "pattern"), _parse(term, "term"), out, pattern, term)
        return PMap(out)
    ps, ts = _term_tokens(pattern, "pattern"), _term_tokens(term, "term")
    if len(ps) != len(ts):
        raise Undefined(f"{pattern!r} and {term!r} have different shapes")
    out = dict(bindings) if bindings is not None else {}
    for p, t in zip(ps, ts):
        if p == "?":
            continue
        if p.startswith("?"):
            name = p[1:]
            if name in out:
                if text(out[name]) != t:
                    raise Undefined(f"?{name} is {out[name]!r}, not {t!r}")
            else:
                out[name] = t
        elif p != t:
            raise Undefined(f"{pattern!r} does not match {term!r}")
    return PMap(out)


def term_subst(term, bindings):
    """subst(term, bindings): `term` with each variable replaced by its binding; undefined if a variable
    has none, so a term is never built from an incomplete match."""
    if _is_nested(term):
        return _render(_subst_node(_parse(term, "term"), bindings, term))
    out = []
    for tok in _term_tokens(term, "term"):
        if tok.startswith("?"):
            name = tok[1:]
            if not name or name not in bindings:
                raise Undefined(f"{tok!r} is not bound")
            out.append(text(bindings[name]))
        else:
            out.append(tok)
    return ":".join(out)


def term_variables(term):
    """variables(term): the names of the variables in `term`, in order of first appearance."""
    seen = []
    if _is_nested(term):
        _node_vars(_parse(term, "term"), seen)
        return tuple(seen)
    for tok in _term_tokens(term, "term"):
        if tok.startswith("?") and len(tok) > 1 and tok[1:] not in seen:
            seen.append(tok[1:])
    return tuple(seen)


# ---- nested terms: s-expressions with variables, a dotted tail, and two-way unification ------------------
#
# A term whose text starts with `(` is nested: atoms and `?X` variables separated by spaces, grouped by
# parentheses, with an optional tail after a lone `.`: "(on ?x (clear ?y))", "(?h . ?t)". A list with a
# tail variable bound to a list is the same term as the flat list ("(a . (b c))" is "(a b c)"). Terms
# are finite and immutable; the printed form is canonical, so equal terms are equal strings. A binding's
# value is the printed form of the term it stands for. Flat `:` terms (above) are unchanged.

_NIL = ("L", (), None)


def _is_nested(x):
    return isinstance(x, str) and x.lstrip().startswith("(")


def _toks(s):
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
        elif c in "()":
            out.append(c)
            i += 1
        else:
            j = i
            while j < n and not s[j].isspace() and s[j] not in "()":
                j += 1
            out.append(s[i:j])
            i = j
    return out


def _mklist(items, tail):
    """A list node, with a list tail spliced in; a tail that is not a variable is an error."""
    items = tuple(items)
    while tail is not None and isinstance(tail, tuple):
        items += tail[1]
        tail = tail[2]
    return ("L", items, tail)


def _parse_node(toks, i, what):
    if i >= len(toks):
        raise Undefined(f"{what}: unexpected end of term")
    t = toks[i]
    if t == ")":
        raise Undefined(f"{what}: unexpected ')'")
    if t != "(":
        if t == ".":
            raise Undefined(f"{what}: unexpected '.'")
        return t, i + 1
    i += 1
    items, tail = [], None
    while True:
        if i >= len(toks):
            raise Undefined(f"{what}: missing ')'")
        t = toks[i]
        if t == ")":
            return _mklist(items, tail), i + 1
        if t == ".":
            if not items or tail is not None:
                raise Undefined(f"{what}: misplaced '.'")
            tail, i = _parse_node(toks, i + 1, what)
            if i >= len(toks) or toks[i] != ")":
                raise Undefined(f"{what}: more than one term after '.'")
            continue
        node, i = _parse_node(toks, i, what)
        items.append(node)


def _parse(x, what, value=False):
    """Parse a term. A string that does not start with `(` is one atom (or variable)."""
    if not isinstance(x, str):
        raise Undefined(f"{what} is not a term: {x!r}")
    if not _is_nested(x):
        if not x or any(c.isspace() or c in "()" for c in x):
            raise Undefined(f"{what} is not a term: {x!r}")
        return x
    toks = _toks(x)
    node, i = _parse_node(toks, 0, what)
    if i != len(toks):
        raise Undefined(f"{what}: text after the term")
    return node


def _render(n):
    if isinstance(n, str):
        return n
    # Unification keeps empty-prefix list nodes internally to compare remainders.
    # Their public representation is the tail variable, never the invalid (. ?t).
    if not n[1] and _is_var(n[2]):
        return n[2]
    parts = [_render(x) for x in n[1]]
    if n[2] is not None:
        parts += [".", _render(n[2])]
    return "(" + " ".join(parts) + ")"


def _is_var(n):
    return isinstance(n, str) and n.startswith("?") and len(n) > 1


def _node_vars(n, seen):
    if isinstance(n, str):
        if _is_var(n) and n[1:] not in seen:
            seen.append(n[1:])
        return
    for x in n[1]:
        _node_vars(x, seen)
    if n[2] is not None:
        _node_vars(n[2], seen)


def _match_node(p, t, b, pattern, term):
    if isinstance(p, str):
        if p == "?":
            return
        if _is_var(p):
            name, val = p[1:], _render(t)
            if name in b:
                if b[name] != val:
                    raise Undefined(f"?{name} is {b[name]!r}, not {val!r}")
            else:
                b[name] = val
            return
        if p != t:
            raise Undefined(f"{pattern!r} does not match {term!r}")
        return
    if isinstance(t, str):
        raise Undefined(f"{pattern!r} does not match {term!r}")
    pi, ti = p[1], t[1]
    if len(pi) > len(ti) or (p[2] is None and (len(pi) != len(ti) or t[2] is not None)):
        raise Undefined(f"{pattern!r} does not match {term!r}")
    for a, c in zip(pi, ti):
        _match_node(a, c, b, pattern, term)
    if p[2] is not None:
        _match_node(p[2], _mklist(ti[len(pi):], t[2]), b, pattern, term)


def _walk(n, sub):
    while isinstance(n, str) and n in sub:
        n = sub[n]
    return n


def _resolve(n, sub):
    n = _walk(n, sub)
    if isinstance(n, str):
        return n
    return _mklist([_resolve(x, sub) for x in n[1]], _resolve(n[2], sub) if n[2] is not None else None)


def _occurs(v, n, sub):
    n = _walk(n, sub)
    if isinstance(n, str):
        return n == v
    return any(_occurs(v, x, sub) for x in n[1]) or (n[2] is not None and _occurs(v, n[2], sub))


def _bind(v, n, sub, a, b):
    if _occurs(v, n, sub):
        raise Undefined(f"{a!r} and {b!r} do not unify (occurs check on {v})")
    sub[v] = n


def _unify_node(x, y, sub, a, b):
    x, y = _walk(x, sub), _walk(y, sub)
    if isinstance(x, str) and isinstance(y, str):
        if x == y or x == "?" or y == "?":
            return
        if _is_var(x):
            return _bind(x, y, sub, a, b)
        if _is_var(y):
            return _bind(y, x, sub, a, b)
        raise Undefined(f"{a!r} and {b!r} do not unify")
    if isinstance(x, str):
        x, y = y, x
    if isinstance(y, str):
        if _is_var(y):
            return _bind(y, x, sub, a, b)
        if y == "?":
            return
        raise Undefined(f"{a!r} and {b!r} do not unify")
    xi, yi = x[1], y[1]
    for p, q in zip(xi, yi):
        _unify_node(p, q, sub, a, b)
    k = min(len(xi), len(yi))
    rx, ry = _mklist(xi[k:], x[2]), _mklist(yi[k:], y[2])
    if not rx[1] and not ry[1]:
        if rx[2] is None and ry[2] is None:
            return
        if rx[2] is None:
            return _unify_node(ry[2], _NIL, sub, a, b)
        if ry[2] is None:
            return _unify_node(rx[2], _NIL, sub, a, b)
        return _unify_node(rx[2], ry[2], sub, a, b)
    if not rx[1]:
        if rx[2] is None:
            raise Undefined(f"{a!r} and {b!r} do not unify")
        return _unify_node(rx[2], ry, sub, a, b)
    if not ry[1]:
        if ry[2] is None:
            raise Undefined(f"{a!r} and {b!r} do not unify")
        return _unify_node(ry[2], rx, sub, a, b)
    raise Undefined(f"{a!r} and {b!r} do not unify")


def _subst_node(n, b, term):
    if isinstance(n, str):
        if n.startswith("?"):
            name = n[1:]
            if not name or name not in b:
                raise Undefined(f"{n!r} is not bound")
            return _parse(text(b[name]), "binding")
        return n
    items = [_subst_node(x, b, term) for x in n[1]]
    tail = _subst_node(n[2], b, term) if n[2] is not None else None
    if tail is not None and isinstance(tail, str):
        raise Undefined(f"the tail of {term!r} is bound to {tail!r}, not to a list")
    return _mklist(items, tail)


def unify(a, b, bindings=None):
    """unify(a, b[, bindings]): the bindings under which the two terms are equal, variables allowed on
    both sides, with an occurs check; undefined if they cannot be made equal. Each binding's value is
    the printed form of its term, with the bindings applied. With a third argument it starts from those
    bindings. Flat `:` terms are rows of atoms, so they unify when they have the same length."""
    flat = isinstance(a, str) and isinstance(b, str) and not _is_nested(a) and not _is_nested(b)

    def node(x, what):
        return _mklist(x.split(":"), None) if flat else _parse(x, what)
    na, nb = node(a, "first term"), node(b, "second term")
    sub = {}
    for k, v in (bindings or {}).items():
        sub["?" + k] = _parse(text(v), "binding")
    _unify_node(na, nb, sub, a, b)
    names = []
    _node_vars(na, names)
    _node_vars(nb, names)
    names += [k for k in (bindings or {}) if k not in names]
    return PMap({k: _render(_resolve("?" + k, sub)) for k in names if _resolve("?" + k, sub) != "?" + k})


def term_items(term):
    """term_items(t): the elements of a proper list term, as printed terms; undefined for anything else."""
    n = _parse(term, "term")
    if isinstance(n, str) or n[2] is not None:
        raise Undefined(f"{term!r} is not a proper list")
    return tuple(_render(x) for x in n[1])


def term_list(items):
    """term_list(xs): the list term whose elements are the terms in `xs`."""
    return _render(_mklist([_parse(text(x), "element") for x in items], None))


def term_head(term):
    """term_head(t): the first element of a non-empty list term."""
    n = _parse(term, "term")
    if isinstance(n, str) or not n[1]:
        raise Undefined(f"{term!r} has no first element")
    return _render(n[1][0])


def term_tail(term):
    """term_tail(t): a non-empty list term without its first element."""
    n = _parse(term, "term")
    if isinstance(n, str) or not n[1]:
        raise Undefined(f"{term!r} has no tail")
    return _render(_mklist(n[1][1:], n[2]))


def term_cons(head, tail):
    """term_cons(h, t): the list term with first element `h` followed by the elements of list term `t`;
    if `t` is a variable the result has it as its tail."""
    h, t = _parse(text(head), "head"), _parse(text(tail), "tail")
    if isinstance(t, str) and not _is_var(t):
        raise Undefined(f"{tail!r} is not a list or a variable")
    return _render(_mklist([h], t))


# name in .pred -> (python callable name in this module, arity or None)
BUILTINS = {
    "len": "length", "capture": "capture", "min": "pmin", "max": "pmax", "sum": "psum",
    "abs": "pabs", "lower": "lower", "upper": "upper", "starts_with": "starts_with",
    "ends_with": "ends_with", "coalesce": "coalesce", "defined": "defined",
    "sorted": "sorted_", "reverse": "reverse", "str": "str_", "range": "prange",
    "slice": "pslice", "int": "to_int", "float": "to_float", "split": "split", "join": "pjoin",
    "match": "term_match", "subst": "term_subst", "variables": "term_variables",
    "unify": "unify", "term_items": "term_items", "term_list": "term_list", "term_head": "term_head",
    "term_tail": "term_tail", "term_cons": "term_cons",
}


def memo(f):
    """A value computed on first use and then reused (a rule's `let` conditions)."""
    cell = []

    def get():
        if not cell:
            cell.append(f())
        return cell[0]
    return get


def _arity(fn):
    params = list(inspect.signature(fn).parameters.values())
    positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    minimum = sum(p.default is p.empty for p in positional)
    maximum = None if any(p.kind is p.VAR_POSITIONAL for p in params) else len(positional)
    return minimum, maximum


# Shared signature registry: fixed, optional, and variadic positional arguments.
BUILTIN_ARITIES = {name: _arity(globals()[impl]) for name, impl in BUILTINS.items()}
BUILTIN_ARITIES.update(min=(1, None), max=(1, None))


def accepts_arity(name, count):
    minimum, maximum = BUILTIN_ARITIES[name]
    return count >= minimum and (maximum is None or count <= maximum)

def equal(a, b):
    """Value equality: exact numeric comparison, with bool distinct from int."""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return len(a) == len(b) and all(
            any(equal(k, other) and equal(v, b[other]) for other in b) for k, v in a.items())
    return a == b
