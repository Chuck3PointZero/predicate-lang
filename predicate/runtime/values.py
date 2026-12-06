# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Value model and the encoding between .pred values and CLIPS slot values.

Scalars map to native CLIPS types (int, float, STRING; bool -> TRUE/FALSE, none -> nil).
Compound values (lists, maps, globs, regexes) are interned and stored as symbols
`pv_<n>`; fact references are stored as `pf_<index>`. Interning is canonical, so CLIPS
equality joins on compound values behave like value equality.
"""
from __future__ import annotations

import re
import weakref

import clips

TRUE = clips.Symbol("TRUE")
FALSE = clips.Symbol("FALSE")
NIL = clips.Symbol("nil")


class Undefined(Exception):
    """An expression has no value (missing key, none, bad capture). Discards the match."""


class Glob(str):
    """A glob pattern: *, **, ?, […]."""
    _cache: dict = {}

    def regex(self):
        r = Glob._cache.get(self)
        if r is None:
            out, i = [], 0
            while i < len(self):
                c = self[i]
                if self.startswith("**", i):
                    out.append(".*")
                    i += 2
                    if i < len(self) and self[i] == "/":
                        i += 1
                        out[-1] = "(?:.*/)?"
                    continue
                if c == "*":
                    out.append("[^/]*")
                elif c == "?":
                    out.append("[^/]")
                elif c == "[":
                    j = self.find("]", i)
                    out.append(self[i:j + 1] if j > 0 else re.escape(c))
                    i = j if j > 0 else i
                else:
                    out.append(re.escape(c))
                i += 1
            r = Glob._cache[self] = re.compile("".join(out))
        return r

    def __repr__(self):
        return f"g{str.__repr__(self)}"


class Regex(str):
    _cache: dict = {}

    def regex(self):
        r = Regex._cache.get(self)
        if r is None:
            r = Regex._cache[self] = re.compile(self)
        return r

    def __repr__(self):
        return f"re{str.__repr__(self)}"


class PMap(dict):
    """Immutable, hashable map value."""

    def __hash__(self):
        return hash(tuple(sorted(self.items(), key=lambda kv: repr(kv[0]))))

    def _ro(self, *a, **k):
        raise TypeError("pred maps are immutable")

    __setitem__ = __delitem__ = update = pop = popitem = clear = setdefault = _ro


def freeze(v):
    """Convert host Python values into .pred values (tuples, PMaps)."""
    if isinstance(v, FactView):
        return FactRef(v.fact_id, v._engine() if v._engine else None)
    if isinstance(v, (Glob, Regex)):
        return v
    if isinstance(v, (list, tuple)):
        return tuple(freeze(x) for x in v)
    if isinstance(v, dict) and not isinstance(v, PMap):
        return PMap({k: freeze(x) for k, x in v.items()})
    return v


def canon(v):
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, (int, float)):
        # Python numeric hashing/equality preserves exact int/float comparisons,
        # including integers beyond double precision; bool was handled above.
        return ("n", v)
    if isinstance(v, Glob):
        return ("g", str(v))
    if isinstance(v, Regex):
        return ("r", str(v))
    if isinstance(v, (list, tuple)):
        return ("l", tuple(canon(x) for x in v))
    if isinstance(v, dict):
        return ("m", tuple(sorted(((canon(k), canon(x)) for k, x in v.items()), key=repr)))
    if hasattr(v, "fact_id"):
        return ("f", v._identity, v.fact_id)
    return (type(v).__name__, v)


class Interner:
    """Canonical compound values <-> `pv_<n>` symbols, shared by every engine in the process.

    Values no live fact refers to are reclaimed by `maybe_sweep`, which engines call between
    firings. Symbol numbers come from a counter and are never reused, so a value interned
    again after being swept gets a fresh name that no stale fact could also be carrying."""
    MIN_SWEEP = 10_000

    def __init__(self):
        self.by_key: dict = {}
        self.by_sym: dict[str, object] = {}
        self._key_of: dict[str, object] = {}
        self._next = 0
        self.engines = weakref.WeakSet()        # every engine whose facts may hold symbols
        self.running = 0                        # engines currently inside Engine.run
        self.threshold = self.MIN_SWEEP

    def symbol(self, v) -> clips.Symbol:
        k = canon(v)
        s = self.by_key.get(k)
        if s is None:
            s = f"pv_{self._next}"
            self._next += 1
            self.by_key[k] = s
            self.by_sym[s] = freeze(v)
            self._key_of[s] = k
        return clips.Symbol(s)

    def live(self) -> set[str]:
        """Symbols held by a fact that still exists in some engine."""
        out = set()
        for e in list(self.engines):
            for f in e.env.facts():
                for _, v in f:
                    if isinstance(v, clips.Symbol) and v.startswith("pv_"):
                        out.add(str(v))
        return out

    def sweep(self) -> int:
        """Drop every value no existing fact refers to; returns how many were dropped."""
        keep = self.live()
        dead = [s for s in self.by_sym if s not in keep]
        for s in dead:
            del self.by_sym[s]
            del self.by_key[self._key_of.pop(s)]
        self.threshold = max(self.MIN_SWEEP, 2 * len(self.by_sym))
        return len(dead)

    def maybe_sweep(self) -> None:
        """Sweep once the table has doubled since the last sweep. Only safe between firings,
        and only when no other engine is mid-run (its in-flight encodes are not yet in a
        fact), hence `running`."""
        if len(self.by_sym) >= self.threshold and self.running <= 1:
            self.sweep()


INTERN = Interner()


def _check_references(value, engine):
    if isinstance(value, (FactRef, FactView)):
        if value._identity is not engine._identity:
            raise TypeError("fact reference belongs to a different engine")
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_references(item, engine)
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_references(key, engine)
            _check_references(item, engine)


def encode(v, engine=None):
    if engine is not None:
        _check_references(v, engine)
    if v is None:
        return NIL
    if isinstance(v, bool):
        return TRUE if v else FALSE
    if isinstance(v, (Glob, Regex)):
        return INTERN.symbol(v)
    if isinstance(v, (int, float, str)):
        return v
    if hasattr(v, "fact_id"):
        return clips.Symbol(f"pf_{v.fact_id}")
    if isinstance(v, (list, tuple, dict)):
        return INTERN.symbol(v)
    raise TypeError(f"cannot store value of type {type(v).__name__} in a fact")


def decode(v, engine=None):
    if isinstance(v, clips.Symbol):
        s = str(v)
        if s == "TRUE":
            return True
        if s == "FALSE":
            return False
        if s == "nil":
            return None
        if s.startswith("pv_"):
            return INTERN.by_sym[s]
        if s.startswith("pf_"):
            return FactRef(int(s[3:]), engine)
        return s
    if isinstance(v, clips.facts.Fact):
        return FactView(v, engine)
    return v


def normalization_spec(t, *, top=False):
    """Numeric representation required by a declared slot type.

    Scalar slots are native, not interned; only numbers inside compound values
    need normalization. Type references are compiler data, not runtime objects.
    """
    name = getattr(t, "name", None)
    args = getattr(t, "args", ())
    if name in ("int", "float"):
        return None if top else ("i" if name == "int" else "f")
    if name == "list" and args:
        inner = normalization_spec(args[0])
        return ("l", inner) if inner is not None else None
    if name in ("tuple", "map") and args:
        inner = tuple(normalization_spec(a) for a in args)
        return ("t" if name == "tuple" else "m", *inner) if any(x is not None for x in inner) else None
    return None


def normalize(v, spec):
    """Read an interned value with its declared numeric representation.

    This never changes the intern store: numerically equal collections still
    share symbols. Booleans, absent optional values and nonintegral floats are
    unchanged. Lists/tuples stay immutable; maps normalize keys and values.
    """
    if spec is None or v is None:
        return v
    if spec == "i":
        return int(v) if isinstance(v, float) and v.is_integer() else v
    if spec == "f":
        return float(v) if isinstance(v, int) and not isinstance(v, bool) else v
    if isinstance(v, (tuple, list)):
        if spec[0] == "l":
            return tuple(normalize(x, spec[1]) for x in v)
        if spec[0] == "t" and len(v) == len(spec) - 1:
            return tuple(normalize(x, sp) for x, sp in zip(v, spec[1:]))
    if isinstance(v, dict) and spec[0] == "m":
        return PMap({normalize(k, spec[1]): normalize(x, spec[2]) for k, x in v.items()})
    return v


def decode_slot(v, engine, template, slot):
    """Decode a fact field using the same contract as compiled slot bindings."""
    info = engine.p.tmap.get(template) if engine is not None else None
    spec = info.normalizations.get(slot) if info is not None else None
    return normalize(decode(v, engine), spec)


class FactRef:
    """A reference to a fact stored in a slot (`ref[T]`); resolves lazily."""
    __slots__ = ("fact_id", "_engine", "_identity")

    def __init__(self, fid, engine):
        self.fact_id = fid
        self._engine = weakref.ref(engine) if engine is not None else None
        self._identity = engine._identity if engine is not None else None

    def resolve(self):
        engine = self._engine() if self._engine else None
        if engine is None:
            raise Undefined(f"dangling fact reference #{self.fact_id}")
        return engine.view(self.fact_id)

    def __getattr__(self, name):
        return getattr(self.resolve(), name)

    def __eq__(self, other):
        return isinstance(other, (FactRef, FactView)) and other._identity is self._identity and other.fact_id == self.fact_id

    def __hash__(self):
        return hash(("fact", self._identity, self.fact_id))

    def __repr__(self):
        return f"#{self.fact_id}"


class FactView:
    """Read-only view of a fact: attribute access to slots, plus identity."""
    __slots__ = ("fact_id", "template", "slots", "_fact", "_engine", "_identity")

    def __init__(self, fact, engine=None):
        self._fact = fact
        self._engine = weakref.ref(engine) if engine is not None else None
        self._identity = engine._identity if engine is not None else None
        self.fact_id = fact.index
        self.template = fact.template.name
        self.slots = {k: decode_slot(v, engine, self.template, k)
                      for k, v in fact if not k.startswith("pred_")}

    @property
    def shadow(self):
        try:
            return self._fact["pred_shadow"] == TRUE
        except Exception:
            return False

    def __getattr__(self, name):
        try:
            return self.slots[name]
        except KeyError:
            raise Undefined(f"{self.template} has no slot {name!r}") from None

    def __getitem__(self, name):
        return self.__getattr__(name)

    def __eq__(self, other):
        return isinstance(other, (FactRef, FactView)) and other._identity is self._identity and other.fact_id == self.fact_id

    def __hash__(self):
        return hash(("fact", self._identity, self.fact_id))

    def __repr__(self):
        inner = ", ".join(f"{k}: {show(v)}" for k, v in self.slots.items())
        return f"{self.template}({inner})"


def show(v) -> str:
    """Render a value the way .pred source would write it."""
    if v is None:
        return "none"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (Glob, Regex)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(show(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{show(k)}: {show(x)}" for k, x in v.items()) + "}"
    return repr(v)


def text(v) -> str:
    """Render a value for string interpolation (strings unquoted)."""
    if isinstance(v, str) and not isinstance(v, (Glob, Regex)):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return repr(v) if isinstance(v, float) else str(v)
    return show(v)
