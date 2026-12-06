# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Static type checking of expressions (spec §5.1, §14.2 item 3).

Gradual: a value whose type is not declared (standard-template slots, untyped extern
results) is `Unknown` and compatible with everything, so the checker reports only
mismatches it can prove. Everything with a declared type is checked strictly: tuples are
not lists, list elements share one type, `bool` is not `int`, and `none` fits only
optional types. `path` and `str` are interchangeable (a path is a normalized string).
"""
from __future__ import annotations

from dataclasses import dataclass

from . import ast as A
from .runtime.ops import BUILTINS, accepts_arity
from .stdlib import STD_TEMPLATES


# ------------------------------------------------------------------ type values
@dataclass(frozen=True)
class T:
    name: str                       # int float str path bool glob regex duration none
    args: tuple = ()                # list(e) map(k, v) tuple(...) enum(name) fact(template)
    optional: bool = False

    def __str__(self):
        if self.name in ("enum", "fact"):
            s = self.args[0] if self.name == "enum" else f"ref[{self.args[0]}]"
        elif self.args:
            s = f"{self.name}[{', '.join(map(str, self.args))}]"
        else:
            s = self.name
        return s + ("?" if self.optional else "")


UNKNOWN = T("unknown")
INT, FLOAT, STR, BOOL, NONE = T("int"), T("float"), T("str"), T("bool"), T("none")
NUM = ("int", "float", "duration")
STRS = ("str", "path")


def List(e):
    return T("list", (e,))


def is_unknown(t):
    return t is None or t.name == "unknown"


def strip(t):
    return T(t.name, t.args) if t.optional else t


def assignable(src: T, dst: T) -> bool:
    """Can a value of type `src` be stored where `dst` is expected?"""
    if is_unknown(src) or is_unknown(dst):
        return True
    if src.name == "none":
        return dst.optional or dst.name == "none"
    if src.optional and not dst.optional:
        return assignable(strip(src), dst)          # checked again at run time
    src, dst = strip(src), strip(dst)
    if src.name in STRS and dst.name in STRS:
        return True
    if src.name in ("int", "duration") and dst.name in ("float", "int", "duration"):
        return dst.name != "int" or src.name in ("int", "duration")
    if src.name != dst.name:
        return False
    if src.name in ("fact", "enum"):
        return src.args == dst.args
    if src.name == "tuple":
        return len(src.args) == len(dst.args) and all(map(assignable, src.args, dst.args))
    return all(assignable(a, b) for a, b in zip(src.args, dst.args))


def join(a: T, b: T) -> T | None:
    """The common type of two branches / list elements, or None if there is none."""
    if is_unknown(a):
        return b
    if is_unknown(b):
        return a
    if a.name == "none":
        return T(b.name, b.args, True)
    if b.name == "none":
        return T(a.name, a.args, True)
    opt = a.optional or b.optional
    a0, b0 = strip(a), strip(b)
    if a0.name in STRS and b0.name in STRS:
        return T("str", (), opt)
    if a0.name in NUM and b0.name in NUM:
        return T("float" if "float" in (a0.name, b0.name) else "int", (), opt)
    if a0.name != b0.name:
        return None
    if a0.name in ("fact", "enum"):
        return T(a0.name, a0.args, opt) if a0.args == b0.args else None
    if a0.name == "tuple":
        if len(a0.args) != len(b0.args):
            return None
        items = [join(x, y) for x, y in zip(a0.args, b0.args)]
        return None if None in items else T("tuple", tuple(items), opt)
    if a0.args:
        items = [join(x, y) for x, y in zip(a0.args, b0.args)]
        return None if None in items else T(a0.name, tuple(items), opt)
    return T(a0.name, (), opt)


def ordered(t: T) -> bool:
    t = strip(t)
    return t.name in NUM + STRS or (t.name in ("list", "tuple"))


# ------------------------------------------------------------------ checker
class TypeChecker:
    def __init__(self, compiler):
        self.c = compiler

    # ---------------------------------------------------------- diagnostics
    def mismatch(self, span, what, expected, got):
        self.c.err("P0321", f"{what}: expected {expected}, found {got}", span)

    # ---------------------------------------------------------- declared types
    def from_ref(self, ty: A.TypeRef | None, span=None) -> T:
        if ty is None:
            return UNKNOWN
        n = ty.name
        args = tuple(self.from_ref(a, span) for a in ty.args)
        if n in ("int", "float", "str", "bool", "path", "glob", "regex", "duration"):
            return T(n, (), ty.optional)
        if n == "list":
            return T("list", args[:1] or (UNKNOWN,), ty.optional)
        if n == "map":
            return T("map", (args + (UNKNOWN, UNKNOWN))[:2], ty.optional)
        if n == "tuple":
            return T("tuple", args, ty.optional)
        if n == "ref":
            return T("fact", (ty.args[0].name if ty.args else "?",), ty.optional)
        if n in self.c.enums:
            return T("enum", (n,), ty.optional)
        if n in self.c.templates:
            return T("fact", (n,), ty.optional)
        self.c.err("P0326", f"unknown type `{n}`", span)
        return UNKNOWN

    def slot_type(self, template, slot) -> T:
        t = self.c.templates.get(template)
        if t is None or t.std or slot not in t.slots:
            return UNKNOWN
        return self.from_ref(t.slots[slot])

    # ---------------------------------------------------------- inference
    def infer(self, e: A.Expr, env: dict) -> T:
        try:
            return self._infer(e, env)
        except RecursionError:
            return UNKNOWN

    def _infer(self, e, env):
        I = lambda x: self.infer(x, env)  # noqa: E731
        if isinstance(e, A.Lit):
            return {"int": INT, "float": FLOAT, "str": STR, "bool": BOOL, "none": NONE,
                    "duration": T("duration"), "glob": T("glob"), "regex": T("regex")}[e.type]
        if isinstance(e, A.Interp):
            for p in e.parts:
                if not isinstance(p, str):
                    I(p)
            return STR
        if isinstance(e, A.Name):
            if e.id in env:
                return env[e.id]
            d = self.c.consts.get(e.id)
            return self.from_ref(d.type) if d else UNKNOWN
        if isinstance(e, A.Field):
            if isinstance(e.obj, A.Name) and e.obj.id in self.c.enums and e.obj.id not in env:
                return T("enum", (e.obj.id,))
            ot = strip(I(e.obj))
            if is_unknown(ot):
                return UNKNOWN
            if ot.name == "fact":
                return self.slot_type(ot.args[0], e.name)
            self.c.err("P0325", f"`.{e.name}`: a value of type {ot} has no fields", e.span,
                       help="use [index] for lists and maps, and .0, .1, … for tuples")
            return UNKNOWN
        if isinstance(e, A.Pos):
            ot = strip(I(e.obj))
            if is_unknown(ot):
                return UNKNOWN
            if ot.name != "tuple":
                self.c.err("P0325", f"`.{e.index}`: only tuples have positions; found {ot}", e.span,
                           help="use [index] for lists")
                return UNKNOWN
            if not 0 <= e.index < len(ot.args):
                self.c.err("P0320", f"tuple {ot} has no position .{e.index}", e.span)
                return UNKNOWN
            return ot.args[e.index]
        if isinstance(e, A.Index):
            ot, it = strip(I(e.obj)), I(e.index)
            if is_unknown(ot):
                return UNKNOWN
            if ot.name == "list":
                if not assignable(it, INT):
                    self.mismatch(e.index.span, "list index", "int", it)
                return ot.args[0]
            if ot.name == "map":
                if not assignable(it, ot.args[0]):
                    self.mismatch(e.index.span, "map key", ot.args[0], it)
                return ot.args[1]
            if ot.name in STRS:
                return STR
            if ot.name == "tuple":
                self.c.err("P0325", "tuples are read by position (.0, .1, …), not [index]", e.span)
                return UNKNOWN
            self.c.err("P0322", f"cannot index a value of type {ot}", e.span)
            return UNKNOWN
        if isinstance(e, A.Unary):
            t = I(e.operand)
            if e.op == "not":
                self.want_bool(e.operand, t, "operand of `not`")
                return BOOL
            if not is_unknown(t) and strip(t).name not in NUM:
                self.c.err("P0322", f"unary `-` needs a number, found {t}", e.span)
            return t
        if isinstance(e, A.Binary):
            return self.binary(e, env)
        if isinstance(e, A.ListLit):
            el = UNKNOWN
            for item in e.items:
                t = I(item)
                j = join(el, t)
                if j is None:
                    self.c.err("P0323", f"list elements have different types ({el} and {t})",
                               item.span, help="lists hold one type; use a tuple for mixed values")
                    return List(UNKNOWN)
                el = j
            return List(el)
        if isinstance(e, A.MapLit):
            kt = vt = UNKNOWN
            for k, v in e.pairs:
                kt = join(kt, I(k)) or kt
                vt2 = join(vt, I(v))
                if vt2 is None:
                    self.c.err("P0323", "map values have different types", v.span)
                else:
                    vt = vt2
            return T("map", (kt, vt))
        if isinstance(e, A.TupleLit):
            return T("tuple", tuple(I(x) for x in e.items))
        if isinstance(e, A.Comp):
            inner = dict(env)
            inner[e.var] = self.elem_type(I(e.iter), e.iter.span)
            if e.cond is not None:
                self.want_bool(e.cond, self.infer(e.cond, inner), "comprehension condition")
            et = self.infer(e.elt, inner)
            if e.kind in ("any", "all"):
                self.want_bool(e.elt, et, f"{e.kind}(…) element")
                return BOOL
            if e.kind == "count":
                return INT
            return List(et)
        if isinstance(e, A.Cond):
            self.want_bool(e.cond, I(e.cond), "condition of `if`")
            a, b = I(e.then), I(e.orelse)
            j = join(a, b)
            if j is None:
                self.c.err("P0321", f"`if` branches have different types ({a} and {b})", e.span)
                return UNKNOWN
            return j
        if isinstance(e, A.LetIn):
            inner = dict(env)
            for target, val in e.bindings:
                self.bind(target, self.infer(val, inner), inner, val.span)
            return self.infer(e.body, inner)
        if isinstance(e, A.Fold):
            inner = dict(env)
            acc_t = I(e.init)
            self.bind(e.acc, acc_t, inner, e.init.span)
            self.bind(e.var, self.elem_type(I(e.iter), e.iter.span), inner, e.iter.span)
            body_t = self.infer(e.body, inner)
            j = join(acc_t, body_t)
            if j is None:
                self.c.err("P0321", f"fold body has type {body_t} but its accumulator starts as "
                           f"{acc_t}", e.body.span)
                return acc_t
            return j
        if isinstance(e, A.Call):
            return self.call(e, env)
        return UNKNOWN

    def elem_type(self, t: T, span) -> T:
        t = strip(t)
        if is_unknown(t):
            return UNKNOWN
        if t.name == "list":
            return t.args[0]
        if t.name in STRS:
            return STR
        if t.name == "map":
            return t.args[0]
        self.c.err("P0322", f"cannot iterate over a value of type {t}", span)
        return UNKNOWN

    def bind(self, target, t: T, env: dict, span):
        if isinstance(target, list):
            ts = strip(t)
            if is_unknown(ts):
                parts = [UNKNOWN] * len(target)
            elif ts.name != "tuple":
                self.c.err("P0319", f"a tuple pattern cannot match a value of type {t}", span)
                parts = [UNKNOWN] * len(target)
            elif len(ts.args) != len(target):
                self.c.err("P0319", f"pattern has {len(target)} parts but the value has type {t}",
                           span)
                parts = [UNKNOWN] * len(target)
            else:
                parts = list(ts.args)
            for sub, pt in zip(target, parts):
                self.bind(sub, pt, env, span)
        elif target != "_":
            env[target] = t

    def want_bool(self, e, t, what):
        if not assignable(t, BOOL):
            self.mismatch(e.span, what, "bool", t)

    def binary(self, e: A.Binary, env) -> T:
        l, r = self.infer(e.left, env), self.infer(e.right, env)
        op = e.op
        L, R = strip(l), strip(r)
        if op in ("and", "or"):
            self.want_bool(e.left, l, f"left of `{op}`")
            self.want_bool(e.right, r, f"right of `{op}`")
            return BOOL
        if op in ("==", "!="):
            if join(l, r) is None:
                self.c.err("P0322", f"cannot compare {l} with {r}", e.span)
            return BOOL
        if op in ("<", "<=", ">", ">="):
            if not (is_unknown(L) or is_unknown(R)) and (join(L, R) is None or not ordered(L)):
                self.c.err("P0322", f"`{op}` cannot order {l} and {r}", e.span)
            return BOOL
        if op in ("in", "notin", "contains", "notcontains"):
            x, xs = (l, R) if op in ("in", "notin") else (r, L)
            if not is_unknown(xs):
                if xs.name == "list" and join(x, xs.args[0]) is None:
                    self.c.err("P0322", f"`{x}` can never be in a {xs}", e.span)
                elif xs.name == "map" and join(x, xs.args[0]) is None:
                    self.c.err("P0322", f"`{x}` can never be a key of {xs}", e.span)
                elif xs.name in STRS and not assignable(x, STR):
                    self.c.err("P0322", f"only a string can be in a string; found {x}", e.span)
                elif xs.name not in ("list", "map", "tuple") + STRS:
                    self.c.err("P0322", f"membership needs a list, map, or string; found {xs}", e.span)
            return BOOL
        if op == "under":
            for side, t in ((e.left, l), (e.right, r)):
                if not assignable(t, T("path")):
                    self.mismatch(side.span, "operand of `under`", "path", t)
            return BOOL
        if op == "matches":
            if not assignable(l, STR):
                self.mismatch(e.left.span, "left of `matches`", "str", l)
            if not is_unknown(R) and R.name not in ("glob", "regex") + STRS:
                self.mismatch(e.right.span, "pattern of `matches`", "glob or regex", r)
            return BOOL
        if op == "+":
            if is_unknown(L) or is_unknown(R):
                return L if is_unknown(R) else R
            if L.name in NUM and R.name in NUM:
                return join(L, R)
            if L.name in STRS and R.name in STRS:
                return STR
            if L.name == "list" and R.name == "list":
                j = join(L, R)
                if j is None:
                    self.c.err("P0322", f"cannot concatenate {l} and {r}", e.span)
                    return L
                return j
            self.c.err("P0322", f"`+` is not defined for {l} and {r}", e.span)
            return UNKNOWN
        if op in ("-", "*", "/", "%"):
            for side, t in ((e.left, l), (e.right, r)):
                if not is_unknown(t) and strip(t).name not in NUM:
                    self.c.err("P0322", f"`{op}` needs numbers, found {t}", side.span)
            if is_unknown(L) or is_unknown(R):
                return UNKNOWN
            return join(L, R) or UNKNOWN
        return UNKNOWN

    def call(self, e: A.Call, env) -> T:
        args = [self.infer(a, env) for a in e.args]
        c = self.c
        if e.func in c.fns or e.func in c.externs:
            if e.func in c.fns:
                d = c.fns[e.func]
                params, ret = d.params, d.ret
            else:
                sig = c.externs[e.func][0]
                params, ret = sig.params, sig.ret
            for (pname, pty), at, ax in zip(params, args, e.args):
                pt = self.from_ref(pty, e.span)
                lit_coerce = isinstance(ax, A.Lit) and ax.type == "str" and \
                    strip(pt).name in ("glob", "regex")
                if not lit_coerce and not assignable(at, pt):
                    self.mismatch(ax.span, f"argument `{pname}` of {e.func}", pt, at)
            return self.from_ref(ret, e.span)
        if e.func in BUILTINS and not accepts_arity(e.func, len(args)):
            return UNKNOWN  # the compiler reports P0308 using the same registry
        return self.builtin(e, args)

    def builtin(self, e, args) -> T:
        f, a = e.func, [strip(x) for x in args]
        first = a[0] if a else UNKNOWN

        def need(i, ok, what):
            if i < len(a) and not is_unknown(a[i]) and not ok(a[i]):
                self.mismatch(e.args[i].span, f"argument {i + 1} of {f}", what, args[i])

        if f == "len":
            need(0, lambda t: t.name in ("list", "map", "tuple") + STRS, "a list, map, tuple, or string")
            return INT
        if f == "capture":
            need(0, lambda t: t.name in ("regex",) + STRS, "regex")
            need(1, lambda t: t.name in STRS, "str")
            return STR
        if f in ("min", "max"):
            if len(a) == 1:
                need(0, lambda t: t.name == "list", "a list")
                return first.args[0] if first.name == "list" else UNKNOWN
            t = UNKNOWN
            for i, x in enumerate(args):
                j = join(t, x)
                if j is None:
                    self.mismatch(e.args[i].span, f"argument {i + 1} of {f}", t, x)
                else:
                    t = j
            return t
        if f == "sum":
            need(0, lambda t: t.name == "list" and (is_unknown(t.args[0]) or t.args[0].name in NUM),
                 "a list of numbers")
            return first.args[0] if first.name == "list" and not is_unknown(first.args[0]) else INT
        if f == "abs":
            need(0, lambda t: t.name in NUM, "a number")
            return first
        if f in ("lower", "upper", "str"):
            if f != "str":
                need(0, lambda t: t.name in STRS, "str")
            return STR
        if f in ("starts_with", "ends_with"):
            need(0, lambda t: t.name in STRS, "str")
            need(1, lambda t: t.name in STRS, "str")
            return BOOL
        if f in ("sorted", "reverse"):
            need(0, lambda t: t.name == "list", "a list")
            return first if first.name == "list" else List(UNKNOWN)
        if f == "range":
            for i in range(len(a)):
                need(i, lambda t: t.name in ("int",), "int")
            return List(INT)
        if f == "slice":
            need(0, lambda t: t.name == "list", "a list")
            need(1, lambda t: t.name == "int", "int")
            need(2, lambda t: t.name == "int", "int")
            return first if first.name == "list" else List(UNKNOWN)
        if f == "int":
            need(0, lambda t: t.name in NUM + STRS, "a string or number")
            return INT
        if f == "float":
            need(0, lambda t: t.name in NUM + STRS, "a string or number")
            return FLOAT
        if f == "split":
            need(0, lambda t: t.name in STRS, "str")
            need(1, lambda t: t.name in STRS, "str")
            return List(STR)
        if f == "join":
            need(0, lambda t: t.name == "list", "a list")
            need(1, lambda t: t.name in STRS, "str")
            return STR
        if f == "match":
            need(0, lambda t: t.name in STRS, "str")
            need(1, lambda t: t.name in STRS, "str")
            need(2, lambda t: t.name == "map", "a map")
            return T("map", (STR, STR))
        if f == "subst":
            need(0, lambda t: t.name in STRS, "str")
            need(1, lambda t: t.name == "map", "a map")
            return STR
        if f == "variables":
            need(0, lambda t: t.name in STRS, "str")
            return List(STR)
        if f == "unify":
            need(0, lambda t: t.name in STRS, "str")
            need(1, lambda t: t.name in STRS, "str")
            if len(args) > 2:
                need(2, lambda t: t.name == "map", "a map")
            return T("map", (STR, STR))
        if f in ("term_head", "term_tail"):
            need(0, lambda t: t.name in STRS, "str")
            return STR
        if f == "term_cons":
            need(0, lambda t: t.name in STRS, "str")
            need(1, lambda t: t.name in STRS, "str")
            return STR
        if f == "term_items":
            need(0, lambda t: t.name in STRS, "str")
            return List(STR)
        if f == "term_list":
            need(0, lambda t: t.name == "list", "a list")
            return STR
        if f == "defined":
            return BOOL
        if f == "coalesce":
            return join(args[0], args[1]) if len(args) == 2 else UNKNOWN
        if f in BUILTINS:
            return UNKNOWN
        return UNKNOWN

    # ---------------------------------------------------------- program walk
    def check_value(self, e: A.Expr, expected: T, env, what):
        if isinstance(e, A.Lit) and e.type == "str" and strip(expected).name in ("glob", "regex"):
            return                                   # literal coercion (§5.1)
        if isinstance(e, A.Lit) and e.type == "none" and not expected.optional and \
                not is_unknown(expected):
            self.c.err("P0321", f"{what}: `none` only fits an optional type; {expected} is not "
                       f"optional", e.span)
            return
        got = self.infer(e, env)
        if not assignable(got, expected):
            self.mismatch(e.span, what, expected, got)

    def check_fact(self, f: A.FactLit, env):
        t = self.c.templates.get(f.template)
        if t is None:
            return
        for s, e in f.slots:
            self.check_value(e, self.slot_type(f.template, s), env, f"{f.template}.{s}")

    def run(self):
        c = self.c
        for d in c.consts.values():
            self.check_value(d.value, self.from_ref(d.type, d.span), {}, f"constant {d.name}")
        for t in c.templates.values():
            if t.std:
                continue
            for s, ty in t.slots.items():
                self.from_ref(ty)
            for s, e in t.defaults.items():
                self.check_value(e, self.slot_type(t.name, s), {}, f"default of {t.name}.{s}")
        for d in c.fns.values():
            env = {p: self.from_ref(ty, d.span) for p, ty in d.params}
            self.check_value(d.body, self.from_ref(d.ret, d.span), env, f"result of {d.name}")
        for f in c.proj.files:
            for d in f.decls:
                if isinstance(d, A.FactsDecl):
                    for fl in d.facts:
                        self.check_fact(fl, {})
                elif isinstance(d, A.RuleDecl):
                    self.rule(d)
                elif isinstance(d, A.TestDecl):
                    self.test(d)

    def rule(self, r: A.RuleDecl):
        for variant in self.c.expand_any(r.when):
            env: dict = {}
            for ce in variant:
                self.ce(ce, env)
            self.actions(r.then, env)

    def ce(self, ce, env):
        if isinstance(ce, A.PatternCE):
            self.pattern(ce.pattern, env)
            if ce.bind:
                env[ce.bind] = T("fact", (ce.pattern.template,))
        elif isinstance(ce, A.CheckCE):
            self.want_bool(ce.expr, self.infer(ce.expr, env), "`check` condition")
        elif isinstance(ce, A.LetCE):
            env[ce.name] = self.infer(ce.expr, env)
        elif isinstance(ce, (A.NotCE, A.ExistsCE)):
            inner = dict(env)
            for x in ce.items:
                self.ce(x, inner)
        elif isinstance(ce, A.ForallCE):
            inner = dict(env)
            self.pattern(ce.cond, inner)
            self.pattern(ce.then, inner)
        elif isinstance(ce, A.JudgedCE) and ce.bind:
            env[ce.bind] = T("fact", ("Judgment",))

    def pattern(self, p: A.Pattern, env):
        for c in p.constraints:
            st = self.slot_type(p.template, c.slot)
            for tt in c.tests:
                if isinstance(tt, A.TVar):
                    if tt.name in self.c.consts:
                        got = self.from_ref(self.c.consts[tt.name].type)
                        if join(got, st) is None:
                            self.c.err("P0302", f"slot `{c.slot}` has type {st}; constant "
                                       f"{tt.name} has type {got}", tt.span)
                    elif tt.name in env:
                        if join(env[tt.name], st) is None:
                            self.c.err("P0302", f"slot `{c.slot}` has type {st}; `{tt.name}` has "
                                       f"type {env[tt.name]}", tt.span)
                    else:
                        env[tt.name] = st
                elif isinstance(tt, A.TLit):
                    self.check_value(tt.expr, st, env, f"test on {p.template}.{c.slot}")
                elif isinstance(tt, A.TList):
                    self.check_value(A.ListLit(tt.span, tt.items), st, env,
                                     f"test on {p.template}.{c.slot}")
                elif isinstance(tt, A.TOp):
                    self.slot_op(p, c, st, tt, env)

    def slot_op(self, p, c, st, tt, env):
        rt = self.infer(tt.expr, env)
        fake = A.Binary(tt.span, tt.op, A.Name(tt.span, "__slot__"), tt.expr)
        if tt.op == "under" and strip(st).name == "list":
            return                                   # reported as P0302 by the compiler
        before = len(self.c.diags)
        self.binary(fake, {**env, "__slot__": st})
        for d in self.c.diags[before:]:
            if d.code in ("P0322", "P0321") and d.span == tt.span:
                d.code = "P0302"
                d.message = f"slot `{c.slot}` ({st}): {d.message}"

    def actions(self, acts, env):
        for a in acts:
            if isinstance(a, A.AssertA):
                self.check_fact(a.fact, env)
            elif isinstance(a, A.ModifyA):
                ft = env.get(a.name)
                if ft is not None and ft.name == "fact":
                    for s, e in a.slots:
                        self.check_value(e, self.slot_type(ft.args[0], s), env,
                                         f"{ft.args[0]}.{s}")
            elif isinstance(a, A.ForA):
                inner = dict(env)
                inner[a.var] = self.elem_type(self.infer(a.iter, env), a.iter.span)
                self.actions(a.body, inner)
            elif isinstance(a, A.IfA):
                self.want_bool(a.cond, self.infer(a.cond, env), "condition of `if`")
                self.actions(a.then, env)
                self.actions(a.orelse, env)
            elif isinstance(a, A.AskA):
                self.infer(a.about, env)
                if a.state is not None:
                    self.infer(a.state, env)
            elif isinstance(a, A.HaltA) and a.reason is not None:
                self.infer(a.reason, env)

    def test(self, t: A.TestDecl):
        for s in t.stmts:
            if isinstance(s, A.ExprS):
                self.want_bool(s.expr, self.infer(s.expr, {}), "test line")
            elif isinstance(s, (A.GivenS, A.HookS)):
                for f in s.facts:
                    self.check_fact(f, {})
            elif isinstance(s, A.AssertS):
                self.check_fact(s.fact, {})
            elif isinstance(s, (A.ExpectS, A.RetractS)) and getattr(s, "pattern", None):
                self.pattern(s.pattern, {})
