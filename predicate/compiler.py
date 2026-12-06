# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Compiler: .pred project -> one Python module driving CLIPS (via clipspy).

Pipeline: parse every file -> build symbol tables -> check and generate in one walk,
collecting diagnostics -> emit `predicate_gen/__init__.py`.

Lowering summary (see docs/compiler.md):
  * templates           -> CLIPS deftemplates in MAIN (exported to every module)
  * modules             -> CLIPS defmodules importing MAIN
  * rule LHS            -> CLIPS patterns wrapped in (logical …); every non-trivial test is a
                           call to `pred_test <n>`, a generated pure Python lambda
  * rule RHS            -> `(pred_fire <n> ?vars…)`; a generated pure function returns the
                           action list, which the runtime applies
  * fn / pred           -> Python functions; extern python -> imported, signature-checked
  * tests               -> Python functions driving predicate.runtime.testing.T
"""
from __future__ import annotations

import difflib
import hashlib
import importlib
import inspect
import itertools
import os
import re
import sys
import time
import tomllib
from dataclasses import dataclass, field

from . import ast as A
from .errors import CheckFailed, Diagnostic, PredError, Span
from .parser import parse_file
from .runtime.ops import BUILTINS, BUILTIN_ARITIES, accepts_arity
from .runtime.values import normalization_spec
from .stdlib import BANDS, DECISIONS, DEFAULT_FOCUS, STD_TEMPLATES, STRATEGIES

SCALAR_LIT = ("str", "int", "float", "bool")


def pystr(s: str) -> str:
    return repr(s)


def clips_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass
class Var:
    kind: str                 # value | fact | let | local
    py: str                   # python name (value/fact/local) or code (let)
    clips: str = ""           # CLIPS variable (value/fact)
    deps: frozenset = frozenset()
    template: str | None = None   # for fact vars
    slot_of: tuple | None = None  # (template, slot) for value vars bound from a slot
    expr: object = None           # for `let` conditions: the expression, memoized in actions


@dataclass
class TemplateInfo:
    name: str
    kind: str
    flows: list[str]
    slots: dict[str, A.TypeRef | None]
    defaults: dict[str, A.Expr]
    key: list[str] | None
    module: str
    std: bool = False


@dataclass
class Project:
    root: str
    files: list[A.SourceFile]
    sources: dict[str, str]
    config: dict


def load_project(root: str) -> Project:
    root = os.path.abspath(root)
    cfg_path = os.path.join(root, "predicate.toml")
    config = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, "rb") as f:
            config = tomllib.load(f)
    paths = []
    for d, dirs, fs in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith(".") and x not in ("__pycache__", "build")]
        paths += [os.path.join(d, f) for f in fs if f.endswith(".pred")]
    paths.sort()
    files, sources, diags = [], {}, []
    for p in paths:
        rel = os.path.relpath(p, root)
        with open(p, encoding="utf-8") as f:
            src = f.read()
        sources[rel] = src
        try:
            files.append(parse_file(rel, src))
        except PredError as e:
            diags.append(e.diag)
    if diags:
        raise CheckFailed(diags)
    return Project(root, files, sources, config)


class Compiler:
    def __init__(self, project: Project):
        self.proj = project
        self.diags: list[Diagnostic] = []
        self.templates: dict[str, TemplateInfo] = {}
        self.consts: dict[str, A.ConstDecl] = {}
        self.enums: dict[str, A.EnumDecl] = {}
        self.fns: dict[str, A.FnDecl] = {}
        self.externs: dict[str, tuple[A.Sig, str]] = {}
        self.judgments: dict[str, A.JudgmentDecl] = {}
        self.rules: dict[tuple[str, str], A.RuleDecl] = {}
        self.modules: dict[str, dict] = {}
        self.owner: dict[str, str] = {}          # global name -> module
        self.uses: dict[str, list[A.UseDecl]] = {}
        self.exprs: list[str] = []
        self.gensym = itertools.count()
        for n, (kind, flows, slots) in STD_TEMPLATES.items():
            self.templates[n] = TemplateInfo(n, kind, flows, {s: None for s in slots}, {}, None,
                                             "std", std=True)

    # ------------------------------------------------------------------ diagnostics
    def err(self, code, msg, span, help=None, notes=None):
        self.diags.append(Diagnostic(code, msg, span, "error", notes or [], help))

    def warn(self, code, msg, span, help=None):
        self.diags.append(Diagnostic(code, msg, span, "warning", [], help))

    def suggest(self, name, candidates):
        m = difflib.get_close_matches(name, list(candidates), n=3, cutoff=0.6)
        return f"did you mean {', '.join('`' + x + '`' for x in m)}?" if m else None

    # ------------------------------------------------------------------ symbol tables
    def collect(self):
        for f in self.proj.files:
            mod = f.module
            info = self.modules.setdefault(mod, {"strategy": "recency", "auto_focus": False,
                                                 "decl": None, "files": []})
            info["files"].append(f.path)
            self.uses.setdefault(mod, [])
            for d in f.decls:
                if isinstance(d, A.ModuleDecl):
                    info["decl"] = d
                    for k, v in d.options.items():
                        if k == "strategy":
                            s = v.id if isinstance(v, A.Name) else None
                            if s not in STRATEGIES:
                                self.err("P0303", f"unknown strategy {s!r}", d.span,
                                         help=f"one of: {', '.join(STRATEGIES)}")
                            else:
                                info["strategy"] = s
                        elif k == "auto_focus":
                            info["auto_focus"] = isinstance(v, A.Lit) and v.value is True
                        elif k == "scope":
                            self.warn("L0901", "module option `scope` is not implemented by this "
                                      "compiler; it is ignored", d.span)
                        else:
                            self.err("P0304", f"unknown module option {k!r}", d.span)
                elif isinstance(d, A.UseDecl):
                    self.uses[mod].append(d)
                elif isinstance(d, A.TemplateDecl):
                    self.define(d.name, d, mod)
                    slots, defaults = {}, {}
                    for s in d.slots:
                        if s.name in slots:
                            self.err("P0305", f"duplicate slot {s.name!r}", s.span)
                        slots[s.name] = s.type
                        if s.default is not None:
                            defaults[s.name] = s.default
                        elif s.type.optional:
                            defaults[s.name] = A.Lit(s.span, None, "none")
                    if d.key:
                        for k in d.key:
                            if k not in slots:
                                self.err("P0306", f"key slot {k!r} is not a slot of {d.name}", d.span)
                    if d.name in STD_TEMPLATES:
                        self.err("P0204", f"{d.name} is a standard template and cannot be redeclared",
                                 d.span)
                    self.templates[d.name] = TemplateInfo(d.name, d.kind, d.flows, slots, defaults,
                                                          d.key, mod)
                elif isinstance(d, A.ConstDecl):
                    self.define(d.name, d, mod)
                    self.consts[d.name] = d
                elif isinstance(d, A.EnumDecl):
                    self.define(d.name, d, mod)
                    self.enums[d.name] = d
                elif isinstance(d, A.FnDecl):
                    self.define(d.name, d, mod)
                    self.fns[d.name] = d
                elif isinstance(d, A.ExternDecl):
                    for s in d.sigs:
                        self.define(s.name, s, mod)
                        self.externs[s.name] = (s, d.pymodule)
                elif isinstance(d, A.JudgmentDecl):
                    self.define(d.name, d, mod)
                    self.judgments[d.name] = d
                elif isinstance(d, A.RuleDecl):
                    if (mod, d.name) in self.rules:
                        self.err("P0205", f"duplicate rule {mod}.{d.name}", d.span)
                    self.rules[(mod, d.name)] = d

    def define(self, name, decl, mod):
        if name in self.owner and name not in ("_",):
            self.err("P0206", f"`{name}` is already declared in module {self.owner[name]}",
                     getattr(decl, "span", None))
            return
        self.owner[name] = mod

    def visible(self, name, mod) -> bool:
        owner = self.owner.get(name)
        if owner is None or owner == mod:
            return True
        for u in self.uses.get(mod, []):
            if u.target.replace(".", "__") == owner and (u.names is None or name in u.names):
                return True
        return False

    def check_visible(self, name, mod, span):
        if not self.visible(name, mod):
            owner = self.owner[name]
            self.err("P0203", f"`{name}` is declared in module {owner} but not imported here", span,
                     help=f"add `use {owner}.*` (or `use {owner}.{{{name}}}`)")

    # ------------------------------------------------------------------ expressions
    def expr(self, e: A.Expr, scope: dict, mod: str, used: set) -> str:
        """Compile an expression to Python source. `used` collects free rule variables."""
        X = lambda x: self.expr(x, scope, mod, used)  # noqa: E731
        if isinstance(e, A.Lit):
            if e.type == "glob":
                return f"_v.Glob({pystr(e.value)})"
            if e.type == "regex":
                self.check_regex(e.value, e.span)
                return f"_v.Regex({pystr(e.value)})"
            return repr(e.value)
        if isinstance(e, A.Interp):
            parts = [pystr(p) if isinstance(p, str) else X(p) for p in e.parts]
            return f"_o.fmt({', '.join(parts)})"
        if isinstance(e, A.Name):
            return self.name_ref(e.id, e.span, scope, mod, used)
        if isinstance(e, A.Field):
            if isinstance(e.obj, A.Name) and e.obj.id in self.enums and e.obj.id not in scope:
                en = self.enums[e.obj.id]
                self.check_visible(en.name, mod, e.span)
                if e.name not in en.members:
                    self.err("P0310", f"enum {en.name} has no member {e.name!r}", e.span,
                             help=self.suggest(e.name, en.members))
                return pystr(e.name)
            if isinstance(e.obj, A.Name) and e.obj.id in scope and scope[e.obj.id].kind == "fact":
                t = scope[e.obj.id].template
                if t in self.templates and e.name not in self.templates[t].slots:
                    self.err("P0301", f"template {t} has no slot {e.name!r}", e.span,
                             help=self.suggest(e.name, self.templates[t].slots))
            import keyword
            if keyword.iskeyword(e.name):
                return f"_o.field({X(e.obj)}, {pystr(e.name)})"
            return f"_o.field({X(e.obj)}, {pystr(e.name)})"
        if isinstance(e, A.Index):
            return f"_o.index({X(e.obj)}, {X(e.index)})"
        if isinstance(e, A.Unary):
            return f"(not {X(e.operand)})" if e.op == "not" else f"(-_o.present({X(e.operand)}))"
        if isinstance(e, A.Binary):
            l, r = X(e.left), X(e.right)
            return {
                "or": f"({l} or {r})", "and": f"({l} and {r})",
                "==": f"_o.equal({l}, {r})", "!=": f"(not _o.equal({l}, {r}))",
                "in": f"_o.member({l}, {r})", "notin": f"(not _o.member({l}, {r}))",
                "contains": f"_o.member({r}, {l})", "notcontains": f"(not _o.member({r}, {l}))",
                "under": f"_o.under({l}, {r})", "matches": f"_o.matches({l}, {r})",
                "+": f"_o.add({l}, {r})", "/": f"_o.div({l}, {r})", "%": f"_o.mod({l}, {r})",
                "-": f"(_o.present({l}) - _o.present({r}))",
                "*": f"(_o.present({l}) * _o.present({r}))",
                **{op: f"(_o.present({l}) {op} _o.present({r}))" for op in ("<", "<=", ">", ">=")},
            }.get(e.op, f"({l} {e.op} {r})")
        if isinstance(e, A.ListLit):
            return "(" + "".join(X(i) + ", " for i in e.items) + ")"
        if isinstance(e, A.MapLit):
            return "_v.PMap({" + ", ".join(f"{X(k)}: {X(v)}" for k, v in e.pairs) + "})"
        if isinstance(e, A.Comp):
            it = X(e.iter)
            inner = dict(scope)
            lv = f"l_{e.var}_{next(self.gensym)}"
            inner[e.var] = Var("local", lv)
            elt = self.expr(e.elt, inner, mod, used)
            cond = f" if {self.expr(e.cond, inner, mod, used)}" if e.cond else ""
            gen = f"{elt} for {lv} in {it}{cond}"
            return {"any": f"any({gen})", "all": f"all({gen})", "count": f"sum(1 for {lv} in {it}{cond})",
                    "list": f"tuple({gen})"}[e.kind]
        if isinstance(e, A.Call):
            if e.func == "fold":
                self.err("P0318", "fold takes a lambda: fold(xs, init, (acc, x) => body)", e.span)
                return "None"
            return self.call(e, scope, mod, used)
        if isinstance(e, A.Cond):
            return f"({X(e.then)} if {X(e.cond)} else {X(e.orelse)})"
        if isinstance(e, A.LetIn):
            inner = dict(scope)
            steps = []
            for target, val in e.bindings:
                code = self.expr(val, inner, mod, used)
                self.check_arity(target, val)
                inner = dict(inner)
                params, shape = self.bind_target(target, inner, e.span)
                steps.append((params, shape, code))
            body = self.expr(e.body, inner, mod, used)
            # sequential bindings: each value sees the earlier names
            for params, shape, code in reversed(steps):
                if shape is None:
                    body = f"(lambda {params[0]}: {body})({code})"
                else:
                    body = f"(lambda {', '.join(params)}: {body})(*_o.destructure({code}, {shape!r}))"
            return body
        if isinstance(e, A.Fold):
            it, init = X(e.iter), X(e.init)
            self.check_arity(e.acc, e.init)
            inner = dict(scope)
            pa, sa = self.bind_target(e.acc, inner, e.span)
            px, sx = self.bind_target(e.var, inner, e.span)
            body = self.expr(e.body, inner, mod, used)
            if sa is None and sx is None:
                return f"_o.fold({it}, {init}, lambda {pa[0]}, {px[0]}: {body})"
            ga, gx = f"l_acc_{next(self.gensym)}", f"l_x_{next(self.gensym)}"
            unpack = f"*_o.destructure({ga}, {sa!r}), *_o.destructure({gx}, {sx!r})"
            return (f"_o.fold({it}, {init}, lambda {ga}, {gx}: "
                    f"(lambda {', '.join(pa + px)}: {body})({unpack}))")
        if isinstance(e, A.TupleLit):
            return "(" + "".join(X(i) + ", " for i in e.items) + ")"
        if isinstance(e, A.Pos):
            if isinstance(e.obj, A.TupleLit) and not 0 <= e.index < len(e.obj.items):
                self.err("P0320", f"tuple has {len(e.obj.items)} elements; there is no .{e.index}",
                         e.span)
            return f"_o.index({X(e.obj)}, {e.index})"
        raise AssertionError(e)

    def bind_target(self, target, scope, span):
        """Bind the names in a target into `scope`; return (python params, shape)."""
        params = []

        def walk(t):
            if isinstance(t, list):
                return tuple(walk(x) for x in t)
            if t in self.consts:
                self.warn("L0103", f"`{t}` shadows a constant", span)
            lv = f"l_{t if t != '_' else 'unused'}_{next(self.gensym)}"
            if t != "_":
                if t in [k for k, v in scope.items() if v.py in params]:
                    self.err("P0207", f"`{t}` is bound twice in one pattern", span)
                scope[t] = Var("local", lv)
            params.append(lv)
            return None
        shape = walk(target)
        return params, shape

    def check_arity(self, target, value):
        """A tuple pattern against a tuple literal must have the same number of parts."""
        if isinstance(target, list) and isinstance(value, A.TupleLit) and \
                len(target) != len(value.items):
            self.err("P0319", f"pattern has {len(target)} parts but the tuple has "
                     f"{len(value.items)}", value.span)

    def name_ref(self, name, span, scope, mod, used):
        v = scope.get(name)
        if v is not None:
            if v.kind == "let":
                used |= v.deps
                return f"({v.py})"
            if v.kind in ("value", "fact"):
                used.add(name)
            return v.py
        if name in self.consts:
            self.check_visible(name, mod, span)
            return f"C_{name}"
        if name in self.fns or name in self.externs:
            self.err("P0307", f"`{name}` is a function; call it with arguments", span)
            return "None"
        later = scope.get("__later__", set())
        if name in later:
            self.err("P0201", f"variable `{name}` is used before it is bound", span,
                     help="move the pattern that binds it above this line")
        else:
            cands = [k for k in scope if not k.startswith("__")] + list(self.consts)
            self.err("P0202", f"unknown name `{name}`", span, help=self.suggest(name, cands))
        return "None"

    def call(self, e: A.Call, scope, mod, used):
        args = [self.expr(a, scope, mod, used) for a in e.args]
        if e.func in self.fns:
            d = self.fns[e.func]
            self.check_visible(e.func, mod, e.span)
            if len(args) != len(d.params):
                self.err("P0308", f"{e.func} takes {len(d.params)} argument(s), got {len(args)}", e.span)
            args = [self.coerce(a, p[1], x) for a, p, x in zip(args, d.params, e.args)]
            return f"F_{e.func}({', '.join(args)})"
        if e.func in self.externs:
            sig, _ = self.externs[e.func]
            self.check_visible(e.func, mod, e.span)
            if len(args) != len(sig.params):
                self.err("P0308", f"{e.func} takes {len(sig.params)} argument(s), got {len(args)}", e.span)
            args = [self.coerce(a, p[1], x) for a, p, x in zip(args, sig.params, e.args)]
            return f"X_{e.func}({', '.join(args)})"
        if e.func in BUILTINS and not accepts_arity(e.func, len(args)):
            lo, hi = BUILTIN_ARITIES[e.func]
            expected = f"at least {lo}" if hi is None else str(lo) if lo == hi else f"{lo} to {hi}"
            self.err("P0308", f"{e.func} takes {expected} argument(s), got {len(args)}", e.span)
        if e.func in BUILTINS:
            return f"_o.{BUILTINS[e.func]}({', '.join(args)})"
        if e.func in ("any", "all", "count"):
            self.err("P0309", f"{e.func}(…) needs a comprehension: {e.func}(x for x in xs [if c])", e.span)
            return "None"
        cands = list(self.fns) + list(self.externs) + list(BUILTINS)
        self.err("P0202", f"unknown function `{e.func}`", e.span, help=self.suggest(e.func, cands))
        return "None"

    def coerce(self, code, ty: A.TypeRef | None, expr: A.Expr | None):
        """String literals become globs / regexes where the target type says so (§5.1)."""
        if ty is None or not isinstance(expr, A.Lit) or expr.type != "str":
            return code
        if ty.name == "glob":
            return f"_v.Glob({code})"
        if ty.name == "regex":
            self.check_regex(expr.value, expr.span)
            return f"_v.Regex({code})"
        if ty.name == "path" and ".." in expr.value.split("/"):
            self.err("P0311", f"path literal {expr.value!r} may not contain `..`", expr.span)
        return code

    def check_regex(self, pattern, span):
        if re.search(r"\\[1-9]|\(\?P=|\(\?<?[=!]", pattern):
            self.err("P0312", "regex uses backreferences or lookaround (linear-time subset only)", span)
        try:
            re.compile(pattern)
        except re.error as ex:
            self.err("P0313", f"invalid regex: {ex}", span)

    # ------------------------------------------------------------------ native CLIPS lowering
    NUM_TYPES = ("int", "float")
    STR_TYPES = ("str", "path")

    def var_type(self, v: Var | None):
        if v is None or v.kind != "value" or v.slot_of is None:
            return None
        t = self.templates.get(v.slot_of[0])
        ty = t.slots.get(v.slot_of[1]) if t else None
        if ty is None or ty.optional or ty.args:
            return None
        if ty.name in self.NUM_TYPES:
            return "num"
        if ty.name in self.STR_TYPES:
            return "str"
        return None

    def native(self, e: A.Expr, scope):
        """Lower simple numeric/string expressions to native CLIPS; (code, type) or None.

        Only expressions whose types are known statically (typed template slots, literals,
        literal constants) are lowered, so CLIPS never sees an argument of the wrong type;
        the runtime type-checks slot values on assert."""
        if isinstance(e, A.Lit):
            if e.type in ("int", "float") and not isinstance(e.value, bool):
                return repr(e.value), "num"
            if e.type == "str":
                return clips_str(e.value), "str"
            return None
        if isinstance(e, A.Name):
            v = scope.get(e.id)
            if v is not None:
                ty = self.var_type(v)
                return (v.clips, ty) if ty else None
            d = self.consts.get(e.id)
            if d is not None and isinstance(d.value, A.Lit) and d.type.name in self.NUM_TYPES + ("str",):
                return self.native(d.value, scope)
            return None
        if isinstance(e, A.Unary):
            x = self.native(e.operand, scope)
            if x is None:
                return None
            if e.op == "-" and x[1] == "num":
                return f"(- 0 {x[0]})", "num"
            if e.op == "not" and x[1] == "bool":
                return f"(not {x[0]})", "bool"
            return None
        if isinstance(e, A.Binary):
            l, r = self.native(e.left, scope), self.native(e.right, scope)
            if l is None or r is None:
                return None
            if e.op in ("+", "-", "*") and l[1] == r[1] == "num":
                return f"({e.op} {l[0]} {r[0]})", "num"
            if e.op in ("<", "<=", ">", ">=") and l[1] == r[1] == "num":
                return f"({e.op} {l[0]} {r[0]})", "bool"
            if e.op in ("==", "!=") and l[1] == r[1]:
                if l[1] == "num":
                    return None  # CLIPS coerces mixed numbers to double, losing integer precision
                op = {("num", "=="): "=", ("num", "!="): "<>", ("str", "=="): "eq",
                      ("str", "!="): "neq", ("bool", "=="): "eq",
                      ("bool", "!="): "neq"}[(l[1], e.op)]
                return f"({op} {l[0]} {r[0]})", "bool"
            if e.op in ("and", "or") and l[1] == r[1] == "bool":
                return f"({e.op} {l[0]} {r[0]})", "bool"
        return None

    def coerce_spec(self, var) -> object:
        """The numeric coercion for a variable bound from a slot (see ops.coerce), or None."""
        if not isinstance(var, Var) or var.slot_of is None:
            return None
        tname, slot = var.slot_of
        info = self.templates.get(tname)
        ref = info.slots.get(slot) if info else None
        if ref is None:
            return None
        return self.type_spec(ref, top=True)

    def type_spec(self, t, top=False):
        return normalization_spec(t, top=top)

    def register(self, code: str, params: list[str], src: Span | None, specs=None) -> int:
        idx = len(self.exprs)
        if specs and any(sp is not None for sp in specs):
            args = ", ".join(p if sp is None else f"_o.coerce({p}, {sp!r})" for p, sp in zip(params, specs))
            code = f"(lambda {', '.join(params)}: {code})({args})"
        self.exprs.append((f"lambda {', '.join(params)}: {code}", str(src) if src else ""))
        return idx

    # ------------------------------------------------------------------ rule LHS
    def lower_rule(self, mod, rule: A.RuleDecl, variant_when, ridx):
        scope: dict[str, Var] = {"__later__": self.bound_names(variant_when)}
        order: list[str] = []          # top-level vars passed to RHS, in binding order
        ces = []
        for ce in variant_when:
            ces.append(self.lower_ce(ce, scope, mod, order, top=True, rule=rule))
        noloop = any(a.name == "no_loop" for a in rule.annotations)
        if noloop:
            fvars = [scope[n].clips for n in order if scope[n].kind == "fact"]
            if fvars:
                ces.append(f"(test (pred_noloop {ridx} {' '.join(fvars)}))")
            else:
                self.warn("L0502", "@no_loop has no effect: the rule binds no facts", rule.span)
        return ces, scope, order

    def bound_names(self, ces):
        out = set()
        for ce in ces:
            if isinstance(ce, A.PatternCE):
                if ce.bind:
                    out.add(ce.bind)
                for c in ce.pattern.constraints:
                    out |= {t.name for t in c.tests if isinstance(t, A.TVar)}
            elif isinstance(ce, A.LetCE):
                out.add(ce.name)
            elif isinstance(ce, A.JudgedCE) and ce.bind:
                out.add(ce.bind)
        return out

    def lower_ce(self, ce, scope, mod, order, top, rule):
        if isinstance(ce, A.PatternCE):
            return self.lower_pattern(ce.pattern, ce.bind, scope, mod, order, top, ce.span)
        if isinstance(ce, A.CheckCE):
            nat = self.native(ce.expr, scope)
            used: set = set()
            code = self.expr(ce.expr, scope, mod, used)   # also checks names
            if nat is not None and nat[1] == "bool":
                return f"(test {nat[0]})"
            params = sorted(used)
            idx = self.register(code, [scope[p].py for p in params], ce.span,
                                [self.coerce_spec(scope[p]) for p in params])
            return f"(test (pred_test {idx}{''.join(' ' + scope[p].clips for p in params)}))"
        if isinstance(ce, A.LetCE):
            if ce.name in self.consts:
                self.warn("L0103", f"`{ce.name}` shadows a constant", ce.span)
            if ce.name in scope and scope[ce.name].kind != "local":
                self.err("P0207", f"`{ce.name}` is already bound", ce.span)
            used: set = set()
            code = self.expr(ce.expr, scope, mod, used)
            scope[ce.name] = Var("let", code, deps=frozenset(used), expr=ce.expr)
            return ""
        if isinstance(ce, (A.NotCE, A.ExistsCE)):
            inner = dict(scope)
            parts = [self.lower_ce(c, inner, mod, [], False, rule) for c in ce.items]
            parts = [p for p in parts if p]
            body = parts[0] if len(parts) == 1 else "(and " + " ".join(parts) + ")"
            if isinstance(ce, A.NotCE):
                return f"(not {body})"
            return f"(exists {' '.join(parts)})"
        if isinstance(ce, A.ForallCE):
            inner = dict(scope)
            a = self.lower_pattern(ce.cond, None, inner, mod, [], False, ce.span)
            b = self.lower_pattern(ce.then, None, inner, mod, [], False, ce.span)
            return f"(forall {a} {b})"
        if isinstance(ce, A.JudgedCE):
            return self.lower_judged(ce, scope, mod, order, top)
        if isinstance(ce, A.AnyCE):
            raise AssertionError("any must be expanded before lowering")
        raise AssertionError(ce)

    def literal_clips(self, e: A.Expr):
        if isinstance(e, A.Lit) and e.type in SCALAR_LIT:
            v = e.value
            if isinstance(v, bool):
                return "TRUE" if v else "FALSE"
            if isinstance(v, str):
                return clips_str(v)
            return repr(v)
        if isinstance(e, A.Lit) and e.type == "none":
            return "nil"
        return None

    def const_clips(self, name):
        d = self.consts[name]
        if d.type.name in ("glob", "regex"):
            return None
        return self.literal_clips(d.value)

    def lower_pattern(self, pat: A.Pattern, bind, scope, mod, order, top, span):
        t = self.templates.get(pat.template)
        if t is None:
            self.err("P0213", f"unknown template `{pat.template}`", pat.span,
                     help=self.suggest(pat.template, self.templates))
            return "(pred_unknown)"
        if not t.std:
            self.check_visible(t.name, mod, pat.span)
        slots_out = []
        for c in pat.constraints:
            if c.slot not in t.slots:
                self.err("P0301", f"template {t.name} has no slot {c.slot!r}", c.span,
                         help=self.suggest(c.slot, t.slots))
                continue
            slots_out.append(self.lower_constraint(t, c, scope, mod, order, top))
        body = f"({t.name}{''.join(' ' + s for s in slots_out if s)})"
        if bind:
            if not top:
                self.err("P0208", "facts can only be named in top-level patterns, not inside "
                         "not / exists / forall", span)
                return body
            if bind in scope and scope[bind].kind != "local":
                self.err("P0207", f"`{bind}` is already bound", span)
            scope[bind] = Var("fact", f"f_{bind}", f"?f_{bind}", template=t.name)
            order.append(bind)
            return f"?f_{bind} <- {body}"
        return body

    def lower_constraint(self, t: TemplateInfo, c: A.Constraint, scope, mod, order, top):
        var_clips = None
        lits = []
        pyparts = []        # python boolean expressions over the slot variable
        slot_var_name = None

        def ensure_var():
            nonlocal var_clips, slot_var_name
            if var_clips is None:
                g = f"g{next(self.gensym)}"
                scope["__" + g] = Var("value", f"v_{g}", f"?v_{g}", slot_of=(t.name, c.slot))
                slot_var_name = "__" + g
                var_clips = f"?v_{g}"
                if top:
                    order.append(slot_var_name)
            return slot_var_name

        deferred = []
        target_type = t.slots.get(c.slot)
        target_kind = target_type.name if target_type else None

        def numeric_literal_needs_test(expr):
            return (isinstance(expr, A.Lit) and expr.type in ("int", "float")
                    and (target_kind != "int" or expr.type != "int"))

        for test in c.tests:
            if isinstance(test, A.TWild):
                continue
            if isinstance(test, A.TVar):
                n = test.name
                if n in self.consts and n not in scope:
                    self.check_visible(n, mod, test.span)
                    lit = self.const_clips(n)
                    if lit is not None and not numeric_literal_needs_test(self.consts[n].value):
                        lits.append(lit)
                    else:
                        deferred.append(("==", f"C_{n}", set(), A.Name(test.span, n)))
                    continue
                v = scope.get(n)
                if v is not None and v.kind == "value":
                    previous = self.templates[v.slot_of[0]].slots.get(v.slot_of[1]) if v.slot_of else None
                    previous_kind = previous.name if previous else None
                    if target_kind in (None, "float") or previous_kind in (None, "float"):
                        ensure_var()
                        deferred.append(("==", v.py, {n}, A.Name(test.span, n)))
                    elif var_clips is None:
                        var_clips, slot_var_name = v.clips, n
                    else:
                        deferred.append(("==", v.py, {n}, A.Name(test.span, n)))
                    continue
                if v is not None and v.kind in ("fact", "let"):
                    used = set(v.deps) if v.kind == "let" else {n}
                    deferred.append(("==", f"({v.py})", used, None))
                    continue
                if n[0].isupper():
                    self.err("P0202", f"unknown constant `{n}`", test.span,
                             help=self.suggest(n, self.consts))
                    continue
                # new binding
                if var_clips is None:
                    scope[n] = Var("value", f"v_{n}", f"?v_{n}", slot_of=(t.name, c.slot))
                    var_clips, slot_var_name = f"?v_{n}", n
                    if top:
                        order.append(n)
                else:
                    scope[n] = Var("let", scope[slot_var_name].py,
                                   deps=frozenset({slot_var_name}))
                continue
            if isinstance(test, A.TLit):
                lit = self.literal_clips(test.expr)
                if lit is not None and not numeric_literal_needs_test(test.expr):
                    lits.append(lit)
                else:
                    used: set = set()
                    deferred.append(("==", self.expr(test.expr, scope, mod, used), used, test.expr))
                continue
            if isinstance(test, A.TOp):
                used = set()
                rhs = self.expr(test.expr, scope, mod, used)
                if test.op == "under" and t.slots.get(c.slot) is not None and \
                        t.slots[c.slot].name == "list":
                    self.err("P0302", f"slot `{c.slot}` has type {t.slots[c.slot]}; `under` expects "
                             f"a single path", test.span,
                             help=f"bind the list and test it with a function, e.g. "
                                  f"`check any(f under … for f in {c.slot})`")
                deferred.append((test.op, rhs, used, test.expr))
                continue
            if isinstance(test, A.TList):
                used = set()
                items = [self.expr(i, scope, mod, used) for i in test.items]
                deferred.append(("==", "(" + "".join(i + ", " for i in items) + ")", used, None))
                continue
        natives = []
        if deferred:
            sv = ensure_var()
            keep = []
            for item in deferred:
                op, _rhs, _used, ast_rhs = item
                lhs_n = (scope[sv].clips, self.var_type(scope[sv]))
                rhs_n = self.native(ast_rhs, scope) if ast_rhs is not None else None
                cop = None
                if rhs_n is not None and lhs_n[1] and lhs_n[1] == rhs_n[1]:
                    if lhs_n[1] == "num" and op in ("<", "<=", ">", ">="):
                        cop = {"==": "=", "!=": "<>"}.get(op, op)
                    elif lhs_n[1] == "str" and op in ("==", "!="):
                        cop = {"==": "eq", "!=": "neq"}[op]
                if cop:
                    natives.append(f":({cop} {lhs_n[0]} {rhs_n[0]})")
                else:
                    keep.append(item)
            deferred = keep
        if deferred:
            sv = ensure_var()
            x = scope[sv].py
            allused = {sv}
            for op, rhs, used, _ast in deferred:
                allused |= used
                pyparts.append({
                    "==": f"_o.equal({x}, {rhs})", "!=": f"(not _o.equal({x}, {rhs}))",
                    **{o: f"(_o.present({x}) {o} _o.present({rhs}))" for o in ("<", "<=", ">", ">=")},
                    "in": f"_o.member({x}, {rhs})", "notin": f"(not _o.member({x}, {rhs}))",
                    "contains": f"_o.member({rhs}, {x})", "notcontains": f"(not _o.member({rhs}, {x}))",
                    "under": f"_o.under({x}, {rhs})", "matches": f"_o.matches({x}, {rhs})",
                }[op])
            params = sorted(allused)
            idx = self.register(" and ".join(pyparts), [scope[p].py for p in params], c.span,
                                [self.coerce_spec(scope[p]) for p in params])
            call = f":(pred_test {idx}{''.join(' ' + scope[p].clips for p in params)})"
        else:
            call = None
        parts = ([var_clips] if var_clips else []) + lits + natives + ([call] if call else [])
        if not parts:
            return ""
        return f"({c.slot} {'&'.join(parts)})"

    def lower_judged(self, ce: A.JudgedCE, scope, mod, order, top):
        j = self.judgments.get(ce.judgment)
        if j is None:
            self.err("P0401", f"unknown judgment `{ce.judgment}`", ce.span,
                     help=self.suggest(ce.judgment, self.judgments))
            return "(pred_unknown)"
        self.check_visible(j.name, mod, ce.span)
        cons = [A.Constraint("q", [A.TLit(ce.span, A.Lit(ce.span, j.name, "str"))], ce.span),
                A.Constraint("about", ce.about, ce.span)]
        if ce.abstained:
            cons.append(A.Constraint("status", [A.TLit(ce.span, A.Lit(ce.span, "abstain", "str"))],
                                     ce.span))
            pat = A.Pattern("Judgment", cons, ce.span)
            return self.lower_pattern(pat, ce.bind, scope, mod, order, top, ce.span)
        if ce.answer not in j.options:
            self.err("P0402", f"judgment {j.name} has no answer {ce.answer!r}", ce.span,
                     help=f"answers: {', '.join(j.options)}")
        cons.append(A.Constraint("status", [A.TLit(ce.span, A.Lit(ce.span, "answered", "str"))], ce.span))
        ans = A.Lit(ce.span, ce.answer, "str")
        cons.append(A.Constraint("answer", [A.TLit(ce.span, ans) if ce.op == "==" else
                                            A.TOp(ce.span, "!=", ans)], ce.span))
        text = self.lower_pattern(A.Pattern("Judgment", cons, ce.span), ce.bind, scope, mod, order,
                                  top, ce.span)
        cv = f"?c{next(self.gensym)}"
        conf = f"(conf {cv}&:(pred_thresh {clips_str(j.name)} {cv}))"
        # splice the threshold constraint into the pattern
        return text[:-1] + " " + conf + ")"

    # ------------------------------------------------------------------ rule RHS
    def actions(self, acts, scope, mod, rule, used) -> str:
        """Compile actions to a Python expression evaluating to a list of action tuples."""
        parts = []
        for a in acts:
            parts.append(self.action(a, scope, mod, rule, used))
        if not parts:
            return "[]"
        if len(parts) == 1:
            return parts[0]
        return "[" + ", ".join("*" + p for p in parts) + "]"

    def action(self, a, scope, mod, rule, used) -> str:
        X = lambda e: self.expr(e, scope, mod, used)  # noqa: E731
        if isinstance(a, A.AssertA):
            slots = self.fact_slots(a.fact, scope, mod, used)
            if a.keep and a.fact.template in DECISIONS and a.fact.template not in ("Advice",):
                self.warn("L0301", f"`keep` on decision template {a.fact.template}", a.span,
                          help="decisions should disappear with their cause; remove `keep`")
            return f"[('assert', {pystr(a.fact.template)}, {slots}, {a.keep})]"
        if isinstance(a, (A.RetractA, A.ModifyA)):
            v = scope.get(a.name)
            if v is None or v.kind != "fact":
                self.err("P0209", f"`{a.name}` is not a named fact in this rule", a.span,
                         help=f"name the pattern: `{a.name} = Template(…)`")
                return "[]"
            used.add(a.name)
            if isinstance(a, A.RetractA):
                return f"[('retract', {v.py})]"
            t = self.templates[v.template]
            for s, _ in a.slots:
                if s not in t.slots:
                    self.err("P0301", f"template {t.name} has no slot {s!r}", a.span,
                             help=self.suggest(s, t.slots))
            slots = "{" + ", ".join(f"{pystr(s)}: {self.coerce(X(e), t.slots.get(s), e)}"
                                    for s, e in a.slots) + "}"
            return f"[('modify', {v.py}, {slots})]"
        if isinstance(a, A.FocusA):
            for m in a.modules:
                if m.replace(".", "__") not in self.modules:
                    self.err("P0210", f"unknown module `{m}`", a.span, help=self.suggest(m, self.modules))
            return f"[('focus', {[m.replace('.', '__') for m in a.modules]!r})]"
        if isinstance(a, A.AskA):
            if a.judgment not in self.judgments:
                self.err("P0401", f"unknown judgment `{a.judgment}`", a.span,
                         help=self.suggest(a.judgment, self.judgments))
            state = X(a.state) if a.state is not None else "None"
            return f"[('ask', {pystr(a.judgment)}, {X(a.about)}, {state})]"
        if isinstance(a, A.HaltA):
            return f"[('halt', {X(a.reason) if a.reason else 'None'})]"
        if isinstance(a, A.ForA):
            it = X(a.iter)
            inner = dict(scope)
            lv = f"l_{a.var}_{next(self.gensym)}"
            inner[a.var] = Var("local", lv)
            body = self.actions(a.body, inner, mod, rule, used)
            return f"[_a for {lv} in {it} for _a in {body}]"
        if isinstance(a, A.IfA):
            return (f"({self.actions(a.then, scope, mod, rule, used)} if {X(a.cond)} "
                    f"else {self.actions(a.orelse, scope, mod, rule, used)})")
        raise AssertionError(a)

    def fact_slots(self, f: A.FactLit, scope, mod, used) -> str:
        t = self.templates.get(f.template)
        if t is None:
            self.err("P0213", f"unknown template `{f.template}`", f.span,
                     help=self.suggest(f.template, self.templates))
            return "{}"
        if not t.std:
            self.check_visible(t.name, mod, f.span)
        given = set()
        out = []
        for s, e in f.slots:
            if s not in t.slots:
                self.err("P0301", f"template {t.name} has no slot {s!r}", f.span,
                         help=self.suggest(s, t.slots))
                continue
            if s in given:
                self.err("P0305", f"slot {s!r} given twice", f.span)
            given.add(s)
            out.append(f"{pystr(s)}: {self.coerce(self.expr(e, scope, mod, used), t.slots[s], e)}")
        if not t.std:
            missing = [s for s in t.slots if s not in given and s not in t.defaults]
            if missing:
                self.err("P0314", f"{t.name} is missing slot(s) {', '.join(missing)}", f.span)
        return "{" + ", ".join(out) + "}"

    # ------------------------------------------------------------------ rules
    def expand_any(self, ces):
        """Expand `any { … } or { … }` into variants (one rule per branch, §6.2)."""
        variants = [[]]
        for ce in ces:
            if isinstance(ce, A.AnyCE):
                branches = [v for br in ce.branches for v in self.expand_any(br)]
                variants = [v + br for v in variants for br in branches]
            else:
                variants = [v + [ce] for v in variants]
        return variants

    def compile_rule(self, mod, rule: A.RuleDecl, out_rules: list):
        info = self.modules[mod]
        sal = rule.salience
        if isinstance(sal, str):
            if sal not in BANDS:
                self.err("P0315", f"unknown salience band {sal!r}", rule.span,
                         help=f"bands: {', '.join(BANDS)}")
                sal = 0
            else:
                sal = BANDS[sal]
        elif sal is None:
            sal = 0
        else:
            band = min(BANDS, key=lambda b: abs(BANDS[b] - sal))
            if sal not in BANDS.values():
                self.warn("L0401", f"raw salience {sal} outside a named band", rule.span,
                          help=f"use a band name (nearest: {band} = {BANDS[band]})")
        shadow = any(a.name == "shadow" for a in rule.annotations)
        src = next((a.args[0] for a in rule.annotations if a.name == "src" and a.args), "")
        variants = self.expand_any(rule.when)
        for vi, when in enumerate(variants):
            ridx = len(out_rules)
            ces, scope, order = self.lower_rule(mod, rule, when, ridx)
            # A `let` condition is a pure expression: the actions compute it once, on first
            # use (lazily, so a branch that never needs it never evaluates it).
            rhs_scope, memos = dict(scope), []
            for n, v in scope.items():
                if isinstance(v, Var) and v.kind == "let" and v.expr is not None:
                    code = self.expr(v.expr, rhs_scope, mod, set())
                    rhs_scope[n] = Var("let", f"m_{n}()", deps=v.deps)
                    memos.append(f"    m_{n} = _o.memo(lambda: {code})\n")
            used: set = set()
            body = self.actions(rule.then, rhs_scope, mod, rule, used)
            params = [scope[n].py for n in order]
            coerce_lines = "".join(f"    {scope[n].py} = _o.coerce({scope[n].py}, {sp!r})\n"
                                   for n in order if (sp := self.coerce_spec(scope[n])) is not None)
            rhs_name = f"_rhs_{ridx}"
            declare = f"(declare (salience {sal})" + (" (auto-focus TRUE)" if info["auto_focus"] else "") + ")"
            lhs = " ".join(c for c in ces if c)
            cname = rule.name + (f"__{vi + 1}" if len(variants) > 1 else "")
            from .runtime.engine import clips_module
            clips_text = (f"(defrule {clips_module(mod)}::{cname} {declare} "
                          f"(logical {lhs}) => (pred_fire {ridx}"
                          f"{''.join(' ' + scope[n].clips for n in order)}))") if lhs else \
                (f"(defrule {clips_module(mod)}::{cname} {declare} => (pred_fire {ridx}))")
            out_rules.append(dict(idx=ridx, module=mod, name=rule.name, clips=clips_text,
                                  rhs=rhs_name, rhs_src=f"def {rhs_name}({', '.join(params)}):\n"
                                                        + coerce_lines + "".join(memos) + f"    return {body}",
                                  args=params, shadow=shadow, src=str(rule.span), rule=rule,
                                  scope=scope))
        self.rule_lints(mod, rule)

    def rule_lints(self, mod, rule: A.RuleDecl):
        pats = {}       # var -> pattern
        bound = self.binding_templates(rule.when)
        matches_judgment = False
        matches_event = False

        def walk(ces):
            nonlocal matches_judgment, matches_event
            for ce in ces:
                if isinstance(ce, A.PatternCE):
                    if ce.bind:
                        pats[ce.bind] = ce.pattern
                    if ce.pattern.template == "Judgment":
                        matches_judgment = True
                    t = self.templates.get(ce.pattern.template)
                    if t is not None and t.kind == "event":
                        matches_event = True
                elif isinstance(ce, A.JudgedCE):
                    matches_judgment = True
                elif isinstance(ce, (A.NotCE, A.ExistsCE)):
                    walk(ce.items)
                elif isinstance(ce, A.AnyCE):
                    for b in ce.branches:
                        walk(b)
                elif isinstance(ce, A.ForallCE):
                    if "Judgment" in (ce.cond.template, ce.then.template):
                        matches_judgment = True
        walk(rule.when)

        def all_actions(acts):
            for a in acts:
                yield a
                if isinstance(a, A.ForA):
                    yield from all_actions(a.body)
                elif isinstance(a, A.IfA):
                    yield from all_actions(a.then)
                    yield from all_actions(a.orelse)
        acts = list(all_actions(rule.then))
        if matches_judgment:
            for a in acts:
                bad = (isinstance(a, A.AssertA) and a.fact.template == "Deny") or \
                      (isinstance(a, (A.RetractA, A.ModifyA)) and
                       bool(bound.get(a.name, set()) & set(DECISIONS)))
                if bad:
                    self.err("P0410", "a rule that matches a judgment cannot assert Deny or mutate a "
                             "decision", a.span,
                             notes=["judgments are advisory (`may_block false`)"],
                             help="assert Advice or Escalate instead, or base the Deny on "
                                  "deterministic facts")
        for a in acts:
            if isinstance(a, A.AssertA) and not a.keep and matches_event:
                t = self.templates.get(a.fact.template)
                if t and t.kind == "state" and t.name not in DECISIONS and not t.std:
                    self.warn("L0302", f"{t.name} is a state template asserted from a rule that matches "
                              f"event facts, without `keep`; it will vanish with the event", a.span,
                              help="add `keep` if it must outlive the event")
        # L0501: the rule can re-match its own modification unless some action in it
        # falsifies its match (a retract of a matched fact, or a modify of a constrained slot)
        if not any(x.name == "no_loop" for x in rule.annotations):
            mods = [a for a in acts if isinstance(a, A.ModifyA) and a.name in pats]
            safe = any(isinstance(a, A.RetractA) and a.name in pats for a in acts)
            # an unconditional assert of a template the rule requires to be absent
            # (`not T(...)` at top level) also ends the match
            negated = {ce.items[0].pattern.template for ce in rule.when
                       if isinstance(ce, A.NotCE) and len(ce.items) == 1
                       and isinstance(ce.items[0], A.PatternCE)}
            if any(isinstance(a, A.AssertA) and a.fact.template in negated for a in rule.then):
                safe = True
            for a in mods:
                pat = pats[a.name]
                modified = {s for s, _ in a.slots}
                for c in pat.constraints:
                    if c.slot not in modified:
                        continue
                    for tt in c.tests:
                        if isinstance(tt, (A.TLit, A.TOp, A.TList)) or \
                                (isinstance(tt, A.TVar) and (tt.name in self.consts or
                                                             self.var_used_elsewhere(tt.name, rule, pat))):
                            safe = True
            if mods and not safe:
                self.warn("L0501", "rule may loop: it modifies a fact its own `when` matches, and "
                          "nothing it does falsifies the match", mods[0].span,
                          help="constrain the pattern on a modified slot, or annotate the rule "
                               "with @no_loop")

    def counter_lint(self):
        """L0503 (spec §12.7): a search rule matches, in every activation, a fact that some
        rule modifies on every firing. Each modify rebuilds all of the search rule's
        activations with that fact as their newest, so under recency/means_ends they tie and
        the search order is lost."""
        # templates modified unconditionally (top-level `modify`, not inside if/for)
        modifiers: dict[str, list[str]] = {}
        for (mod, name), r in self.rules.items():
            pats = {ce.bind: ce.pattern.template for ce in r.when
                    if isinstance(ce, A.PatternCE) and ce.bind}
            for a in r.then:
                if isinstance(a, A.ModifyA) and a.name in pats:
                    modifiers.setdefault(pats[a.name], []).append((mod, name))
        for (mod, name), s in self.rules.items():
            if self.modules[mod]["strategy"] not in ("recency", "means_ends"):
                continue
            top = [ce for ce in s.when if isinstance(ce, A.PatternCE)]
            matched = {ce.pattern.template for ce in top}
            asserted = set()
            stack = list(s.then)
            while stack:
                a = stack.pop()
                if isinstance(a, A.AssertA):
                    asserted.add(a.fact.template)
                elif isinstance(a, A.ForA):
                    stack.extend(a.body)
                elif isinstance(a, A.IfA):
                    stack.extend(a.then + a.orelse)
            for ce in top:
                t = ce.pattern.template
                # only rules that can fire while this module holds the focus: its own rules
                # and rules in auto_focus modules (other modules run in other phases)
                mods_t = [f"{m}.{n}" for m, n in modifiers.get(t, [])
                          if m == mod or self.modules[m]["auto_focus"]]
                if not mods_t:
                    continue
                generative = (matched - {t}) & asserted
                if not generative:
                    continue
                joined = any(isinstance(tt, A.TVar) and tt.name not in self.consts and
                             self.var_used_elsewhere(tt.name, s, ce.pattern)
                             for c in ce.pattern.constraints for tt in c.tests)
                if joined or any(isinstance(tt, (A.TLit, A.TOp, A.TList))
                                 for c in ce.pattern.constraints for tt in c.tests):
                    continue
                self.warn("L0503", f"every activation of {mod}.{name} matches the same {t} fact, "
                          f"which {', '.join(sorted(set(mods_t)))} modifies on every firing",
                          ce.span,
                          help=f"each modify rebuilds all of {name}'s activations with {t} as their "
                               f"newest fact, so under `{self.modules[mod]['strategy']}` they tie "
                               f"and the search order is lost; keep {t} out of {name} (assert a "
                               f"marker fact and fold it into {t} in a separate rule)")

    def salience_of(self, rule) -> int:
        sal = rule.salience
        if isinstance(sal, str):
            return BANDS.get(sal, 0)
        return 0 if sal is None else sal

    def derivation_lint(self):
        """L0504: a rule acts permanently on derived state that may not be settled yet.

        A logically supported fact exists only once the rule deriving it has fired. Within
        a module, a rule whose band is not below the deriving rule's may fire first. Two
        cases are hazardous for a rule that keeps, retracts, modifies, focuses, halts or
        asks (a pure derivation is not: truth maintenance withdraws what it concluded
        early):
          * it negates a derived template: the fact may just not be derived yet;
          * it matches a derived template whose own deriving rule negates another derived
            template: the fact can exist for a while when it should not (the frontier bug
            of the QBF searcher).
        A positive match of a derived fact is otherwise safe: a missing fact only delays
        the reader, and a fact whose support goes is retracted at once."""
        def actions(acts):
            for a in acts:
                yield a
                if isinstance(a, A.ForA):
                    yield from actions(a.body)
                elif isinstance(a, A.IfA):
                    yield from actions(a.then)
                    yield from actions(a.orelse)

        def reads(ces, negated=False):
            """(template, negated, span) for every pattern, nested ones included."""
            for ce in ces:
                if isinstance(ce, A.PatternCE):
                    yield ce.pattern.template, negated, ce.span
                elif isinstance(ce, A.NotCE):
                    yield from reads(ce.items, not negated)
                elif isinstance(ce, A.ExistsCE):
                    yield from reads(ce.items, negated)
                elif isinstance(ce, A.AnyCE):
                    for br in ce.branches:
                        yield from reads(br, negated)
                elif isinstance(ce, A.ForallCE):     # not (cond and not then)
                    yield ce.cond.template, True, ce.span
                    yield ce.then.template, True, ce.span

        derivers: dict[tuple[str, str], list[tuple[str, int]]] = {}
        for (mod, name), r in self.rules.items():
            for a in actions(r.then):
                if isinstance(a, A.AssertA) and not a.keep:
                    derivers.setdefault((mod, a.fact.template), []).append((name, self.salience_of(r)))

        # a derived template that can be present when it should not be: a deriving rule D
        # negates a template U derived by E, and E does not outrank D (D may fire first)
        premature: dict[tuple[str, str], list[tuple[int, str, str, str]]] = {}
        for (mod, name), r in self.rules.items():
            band_d = self.salience_of(r)
            out = {a.fact.template for a in actions(r.then) if isinstance(a, A.AssertA) and not a.keep}
            for u, neg, _span in reads(r.when):
                if not neg:
                    continue
                for e, band_e in derivers.get((mod, u), []):
                    if e != name and band_e <= band_d:
                        for t in out:
                            premature.setdefault((mod, t), []).append((band_e, name, u, e))

        for (mod, name), r in self.rules.items():
            acts = list(actions(r.then))
            if not any((isinstance(a, A.AssertA) and a.keep) or
                       isinstance(a, (A.RetractA, A.ModifyA, A.FocusA, A.HaltA, A.AskA)) for a in acts):
                continue
            band = self.salience_of(r)
            seen = set()
            for t, neg, span in reads(r.when):
                if (t, neg) in seen:
                    continue
                seen.add((t, neg))
                if neg:
                    early = sorted({d for d, b in derivers.get((mod, t), []) if d != name and b <= band})
                    if early:
                        self.warn("L0504", f"{mod}.{name} can act on the absence of {t} before it is "
                                  f"derived: {', '.join(early)} derive{'s' if len(early) == 1 else ''} "
                                  f"it in a band that does not outrank {name}'s", span,
                                  help=f"a derived fact exists only once its rule has fired; give "
                                       f"{', '.join(early)} a higher band than {name} (`sense` is for "
                                       f"deriving facts), or move {name} below")
                else:
                    causes = sorted({(d, u, e) for b, d, u, e in premature.get((mod, t), []) if b <= band})
                    if causes:
                        d, u, e = causes[0]
                        self.warn("L0504", f"{mod}.{name} can act on {t} while it is wrong: {d} derives "
                                  f"it from the absence of {u}, which {e} may not have derived yet",
                                  span,
                                  help=f"give {e} a higher band than {d} and {name} (`sense` is for "
                                       f"deriving facts), so {u} is complete before {t} is used")

    def var_used_elsewhere(self, name, rule, own_pattern) -> bool:
        def in_expr(e):
            if isinstance(e, A.Name):
                return e.id == name
            return any(in_expr(v) for v in vars(e).values() if isinstance(v, A.Expr)) or any(
                in_expr(i) for v in vars(e).values() if isinstance(v, list)
                for i in v if isinstance(i, A.Expr))

        def in_tests(tests):
            return any((isinstance(t, A.TVar) and t.name == name) or
                       (isinstance(t, (A.TOp, A.TLit)) and in_expr(t.expr)) for t in tests)

        for ce in self.flat_ces(rule.when):
            if isinstance(ce, A.CheckCE) and in_expr(ce.expr):
                return True
            if isinstance(ce, A.PatternCE) and ce.pattern is not own_pattern and any(
                    in_tests(c.tests) for c in ce.pattern.constraints):
                return True
        return False

    # ------------------------------------------------------------------ tests
    def expect_preds(self, pat: A.Pattern, mod) -> str:
        t = self.templates.get(pat.template)
        if t is None:
            self.err("P0213", f"unknown template `{pat.template}`", pat.span,
                     help=self.suggest(pat.template, self.templates))
            return "[]"
        preds = []
        for c in pat.constraints:
            if c.slot not in t.slots:
                self.err("P0301", f"template {t.name} has no slot {c.slot!r}", c.span,
                         help=self.suggest(c.slot, t.slots))
                continue
            parts = []
            for test in c.tests:
                if isinstance(test, A.TWild):
                    continue
                if isinstance(test, A.TVar):
                    if test.name in self.consts:
                        parts.append(f"(x == C_{test.name})")
                    else:
                        self.err("P0202", f"unknown name `{test.name}` in test pattern (tests have no "
                                 f"variables)", test.span)
                    continue
                if isinstance(test, A.TLit):
                    parts.append(f"(x == {self.coerce(self.expr(test.expr, {}, mod, set()), t.slots[c.slot], test.expr)})")
                elif isinstance(test, A.TOp):
                    rhs = self.expr(test.expr, {}, mod, set())
                    parts.append({
                        "==": f"(x == {rhs})", "!=": f"(x != {rhs})", "<": f"(x < {rhs})",
                        "<=": f"(x <= {rhs})", ">": f"(x > {rhs})", ">=": f"(x >= {rhs})",
                        "in": f"_o.member(x, {rhs})", "notin": f"(not _o.member(x, {rhs}))",
                        "contains": f"_o.member({rhs}, x)", "notcontains": f"(not _o.member({rhs}, x))",
                        "under": f"_o.under(x, {rhs})", "matches": f"_o.matches(x, {rhs})"}[test.op])
                elif isinstance(test, A.TList):
                    items = [self.expr(i, {}, mod, set()) for i in test.items]
                    parts.append("(x == (" + "".join(i + ", " for i in items) + "))")
            if parts:
                preds.append(f"({pystr(c.slot)}, lambda x: {' and '.join(parts)})")
        return "[" + ", ".join(preds) + "]"

    def pattern_text(self, pat: A.Pattern, src: str) -> str:
        return pat.template + "(…)" if not src else src

    def rule_ref_ok(self, ref, span):
        if "." not in ref:
            self.err("P0211", f"rule reference `{ref}` must be module.rule", span)
            return
        m, r = ref.rsplit(".", 1)
        if (m.replace(".", "__"), r) not in self.rules:
            cands = [f"{a}.{b}" for a, b in self.rules]
            self.err("P0212", f"unknown rule `{ref}`", span, help=self.suggest(ref, cands))

    def compile_test(self, mod, t: A.TestDecl, src_text) -> str:
        lines = []
        fname = f"_test_{next(self.gensym)}"
        lines.append(f"def {fname}(t):")
        if t.is_pred:
            if t.name not in self.fns and t.name not in self.externs:
                self.warn("L0601", f"`test pred {t.name}`: no function named {t.name}", t.span)
            for s in t.stmts:
                code = self.expr(s.expr, {}, mod, set())
                text = self.snippet(s.span, src_text)
                lines.append(f"    t.truth(lambda: {code}, {pystr(text)})")
        else:
            for s in t.stmts:
                lines.extend("    " + l for l in self.test_stmt(s, mod, src_text))
        if len(lines) == 1:
            lines.append("    pass")
        return fname, "\n".join(lines)

    def snippet(self, span, src):
        try:
            return src.splitlines()[span.line - 1].strip()
        except (IndexError, AttributeError):
            return ""

    def facts_code(self, facts, mod):
        return "[" + ", ".join(f"({pystr(f.template)}, {self.fact_slots(f, {}, mod, set())})"
                               for f in facts) + "]"

    def test_stmt(self, s, mod, src) -> list[str]:
        text = pystr(self.snippet(s.span, src))
        if isinstance(s, A.GivenS):
            return [f"t.given({self.facts_code(s.facts, mod)}, only={s.only})"]
        if isinstance(s, A.HookS):
            return [f"t.hook({pystr(s.name)}, {self.facts_code(s.facts, mod)})"]
        if isinstance(s, A.RunS):
            return [f"t.run({s.budget!r})"]
        if isinstance(s, A.AssertS):
            return [f"t.assert_({pystr(s.fact.template)}, {self.fact_slots(s.fact, {}, mod, set())})"]
        if isinstance(s, A.RetractS):
            return [f"t.retract({pystr(s.pattern.template)}, {self.expect_preds(s.pattern, mod)}, {text})"]
        if isinstance(s, A.JudgeS):
            j = self.judgments.get(s.judgment)
            if j is None:
                self.err("P0401", f"unknown judgment `{s.judgment}`", s.span)
            elif s.answer != "abstain" and s.answer not in j.options:
                self.err("P0402", f"judgment {j.name} has no answer {s.answer!r}", s.span)
            return [f"t.judge({pystr(s.judgment)}, {self.expr(s.about, {}, mod, set())}, "
                    f"{pystr(s.answer)}, {s.conf!r})"]
        if isinstance(s, A.ExpectS):
            if s.kind in ("fired", "notfired", "order"):
                for r in s.rules:
                    self.rule_ref_ok(r, s.span)
                refs = [r.rsplit(".", 1)[0].replace(".", "__") + "." + r.rsplit(".", 1)[1]
                        if "." in r else r for r in s.rules]
                fn = {"fired": "expect_fired", "notfired": "expect_not_fired", "order": "expect_order"}[s.kind]
                return [f"t.{fn}({refs!r})"]
            if s.kind in ("fact", "nofact"):
                return [f"t.expect_fact({pystr(s.pattern.template)}, {self.expect_preds(s.pattern, mod)}, "
                        f"{text}, negate={s.kind == 'nofact'})"]
            if s.kind == "retracted":
                return [f"t.expect_retracted({pystr(s.pattern.template)}, "
                        f"{self.expect_preds(s.pattern, mod)}, {text})"]
            if s.kind == "output":
                t = self.templates.get(s.pattern.template)
                if t is not None and not t.std and "output" not in t.flows:
                    self.err("P0316", f"{t.name} is not an output template", s.span)
                return [f"t.expect_output({pystr(s.pattern.template)}, "
                        f"{self.expect_preds(s.pattern, mod)}, {text})"]
            if s.kind == "verdict":
                if s.verdict not in ("allow", "warn", "escalate", "block"):
                    self.err("P0317", f"unknown verdict {s.verdict!r}", s.span,
                             help="allow, warn, escalate, or block")
                return [f"t.expect_verdict({pystr(s.verdict)}, {s.rule!r})"]
            if s.kind == "quiescent":
                return ["t.expect_quiescent()"]
        if isinstance(s, A.ExprS):
            return [f"t.truth(lambda: {self.expr(s.expr, {}, mod, set())}, {text})"]
        raise AssertionError(s)

    # ------------------------------------------------------------------ externs
    def check_externs(self):
        from .runtime.engine import load_extern
        for name, (sig, pymod) in self.externs.items():
            try:
                m = load_extern(self.proj.root, pymod)
            except Exception as e:  # noqa: BLE001
                self.err("P0501", f"cannot import python module {pymod!r}: {e}", sig.span)
                continue
            fn = getattr(m, name, None)
            if fn is None or not callable(fn):
                self.err("P0502", f"python module {pymod} has no function {name}", sig.span)
                continue
            try:
                params = list(inspect.signature(fn).parameters.values())
            except (TypeError, ValueError):
                continue
            if len(params) != len(sig.params):
                self.err("P0502", f"Python {sig.kind} `{name}` does not match its declared signature",
                         sig.span, notes=[f"declared with {len(sig.params)} parameter(s); defined "
                                          f"with {len(params)} in {pymod}"])

    # ------------------------------------------------------------------ judgments
    def check_judgments(self, rules_out):
        abstained = set()
        for r in self.rules.values():
            stack = list(r.when)
            while stack:
                ce = stack.pop()
                if isinstance(ce, A.JudgedCE) and ce.abstained:
                    abstained.add(ce.judgment)
                elif isinstance(ce, (A.NotCE, A.ExistsCE)):
                    stack.extend(ce.items)
                elif isinstance(ce, A.AnyCE):
                    for b in ce.branches:
                        stack.extend(b)
        for j in self.judgments.values():
            if j.items.get("may_block") != "false":
                self.err("P0413", f"judgment {j.name} must declare `may_block false`", j.span)
            pol = j.items.get("abstain", "ignore")
            if pol not in ("ignore", "note", "advise", "escalate"):
                self.err("P0414", f"unknown abstain policy {pol!r}", j.span)
            elif pol != "ignore" and j.name not in abstained:
                self.err("P0411", f"judgment {j.name} has abstain policy `{pol}` but no `abstained "
                         f"{j.name}(…)` rule", j.span)
            if "question" not in j.items:
                self.err("P0415", f"judgment {j.name} has no question", j.span)
        # P0412: comparing a judgment's confidence with a literal
        for r in rules_out:
            for ce in self.flat_ces(r["rule"].when):
                if isinstance(ce, A.CheckCE):
                    for b in self.binaries(ce.expr):
                        if b.op in ("<", "<=", ">", ">=") and any(
                                self.is_conf(x, r["scope"]) for x in (b.left, b.right)) and any(
                                isinstance(x, A.Lit) for x in (b.left, b.right)):
                            self.err("P0412", "rules never compare a judgment's confidence against a "
                                     "literal threshold", ce.span,
                                     help="use `judged j(about: k) == answer`; the threshold comes "
                                          "from the calibration file")

    def check_judgment_influence(self):
        """Conservative, template-level data/control dependencies across rules."""
        def references(ty):
            if ty is None:
                return set()
            if ty.name == "ref" and ty.args:
                return {ty.args[0].name}
            return set().union(*(references(a) for a in ty.args)) if ty.args else set()

        ref_edges = {name: set().union(*(references(ty) for ty in t.slots.values()))
                     for name, t in self.templates.items()}

        def reads(ces):
            out = set()
            for ce in ces:
                if isinstance(ce, A.PatternCE):
                    out.add(ce.pattern.template)
                elif isinstance(ce, A.JudgedCE):
                    out.add("Judgment")
                elif isinstance(ce, (A.NotCE, A.ExistsCE)):
                    out.update(reads(ce.items))
                elif isinstance(ce, A.AnyCE):
                    for branch in ce.branches:
                        out.update(reads(branch))
                elif isinstance(ce, A.ForallCE):
                    out.update((ce.cond.template, ce.then.template))
            # Reading a typed reference may observe later changes to its referent.
            pending = list(out)
            while pending:
                for target in ref_edges.get(pending.pop(), set()) - out:
                    out.add(target)
                    pending.append(target)
            return out

        def actions(acts):
            for a in acts:
                yield a
                if isinstance(a, A.ForA):
                    yield from actions(a.body)
                elif isinstance(a, A.IfA):
                    yield from actions(a.then)
                    yield from actions(a.orelse)

        info = []
        for (mod, name), rule in self.rules.items():
            bound = self.binding_templates(rule.when)
            effects = []
            for a in actions(rule.then):
                targets = ({a.fact.template} if isinstance(a, A.AssertA) else
                           bound.get(a.name, set()) if isinstance(a, (A.RetractA, A.ModifyA))
                           else set())
                # Every alternative is a possible runtime effect. Preserve actions
                # without a fact target too (notably focus and halt).
                effects.extend((a, target) for target in sorted(targets) or [None])
            info.append((f"{mod}.{name}", reads(rule.when), effects))

        influence = {"Judgment": ["Judgment"]}
        changed = True
        while changed:
            changed = False
            for name, inputs, effects in info:
                sources = sorted(inputs & influence.keys())
                if not sources:
                    continue
                path = influence[sources[0]] + [name]
                for _action, target in effects:
                    if target and target not in influence:
                        influence[target] = path + [target]
                        changed = True

        # Retraction/modification of deterministic support can withdraw a decision
        # through truth maintenance, even without matching the decision directly.
        support = set(DECISIONS)
        changed = True
        while changed:
            changed = False
            for _name, inputs, effects in info:
                if any(isinstance(a, A.AssertA) and not a.keep and t in support for a, t in effects):
                    more = inputs - support
                    support.update(more)
                    changed = changed or bool(more)

        for name, inputs, effects in info:
            sources = sorted(inputs & influence.keys())
            if not sources:
                continue
            path = influence[sources[0]] + [name]
            for action, target in effects:
                forbidden = ((isinstance(action, A.AssertA) and target == "Deny") or
                             (isinstance(action, (A.RetractA, A.ModifyA)) and target in support) or
                             isinstance(action, (A.FocusA, A.HaltA)))
                if forbidden and not any(d.code == "P0410" and d.span == action.span for d in self.diags):
                    self.err("P0410", f"judgment-influenced rule {name} cannot change a hard verdict "
                             f"or decision support ({target or type(action).__name__})", action.span,
                             notes=["dependency: " + " -> ".join(path)],
                             help="keep advisory consequences separate from deterministic decision state")

    def binding_templates(self, ces):
        """Conservative binding targets shared by local and transitive gates.

        Alternative branches may reuse a variable for different templates; a
        dictionary update would discard security-relevant earlier alternatives.
        """
        out = {}
        for ce in self.flat_ces(ces):
            if isinstance(ce, A.PatternCE) and ce.bind:
                out.setdefault(ce.bind, set()).add(ce.pattern.template)
            elif isinstance(ce, A.JudgedCE) and ce.bind:
                out.setdefault(ce.bind, set()).add("Judgment")
        return out

    def flat_ces(self, ces):
        for ce in ces:
            yield ce
            if isinstance(ce, (A.NotCE, A.ExistsCE)):
                yield from self.flat_ces(ce.items)
            elif isinstance(ce, A.AnyCE):
                for b in ce.branches:
                    yield from self.flat_ces(b)

    def binaries(self, e):
        if isinstance(e, A.Binary):
            yield e
            yield from self.binaries(e.left)
            yield from self.binaries(e.right)
        elif isinstance(e, A.Unary):
            yield from self.binaries(e.operand)

    def is_conf(self, e, scope):
        if isinstance(e, A.Field) and e.name == "conf" and isinstance(e.obj, A.Name):
            v = scope.get(e.obj.id)
            return v is not None and v.template == "Judgment"
        if isinstance(e, A.Name):
            v = scope.get(e.id)
            return v is not None and v.slot_of == ("Judgment", "conf")
        return False

    def check_recursion(self):
        def calls(value):
            if isinstance(value, A.Call):
                yield value.func
            if isinstance(value, A.Expr):
                for child in vars(value).values():
                    yield from calls(child)
            elif isinstance(value, (list, tuple)):
                for child in value:
                    yield from calls(child)

        graph = {name: set(calls(fn.body)) & self.fns.keys() for name, fn in self.fns.items()}
        finished = set()
        for start in graph:
            if start in finished:
                continue
            path, active = [start], {start}
            stack = [(start, iter(sorted(graph[start])))]
            while stack:
                name, children = stack[-1]
                child = next(children, None)
                if child is None:
                    finished.add(name)
                    active.remove(name)
                    path.pop()
                    stack.pop()
                elif child in active:
                    cycle = path[path.index(child):] + [child]
                    self.err("P0217", "recursive function calls: " + " -> ".join(cycle),
                             self.fns[name].span, help="in-language functions must have an acyclic call graph")
                elif child not in finished:
                    path.append(child)
                    active.add(child)
                    stack.append((child, iter(sorted(graph[child]))))

    # ------------------------------------------------------------------ driver
    def compile(self) -> str:
        self.collect()
        for mod, us in self.uses.items():
            for u in us:
                if u.target.replace(".", "__") not in self.modules:
                    self.err("P0210", f"unknown module `{u.target}`", u.span,
                             help=self.suggest(u.target, self.modules))
        self.check_recursion()
        self.check_externs()
        from .typecheck import TypeChecker
        TypeChecker(self).run()
        rules_out: list[dict] = []
        tests_out: list[tuple] = []
        fn_defs, const_defs, facts_defs = [], [], []
        for f in self.proj.files:
            src = self.proj.sources[f.path]
            for d in f.decls:
                mod = f.module
                if isinstance(d, A.RuleDecl):
                    self.compile_rule(mod, d, rules_out)
                elif isinstance(d, A.FnDecl):
                    scope = {}
                    for p, ty in d.params:
                        if p in self.consts:
                            self.warn("L0103", f"parameter `{p}` shadows a constant", d.span)
                        scope[p] = Var("local", f"a_{p}")
                    body = self.expr(d.body, scope, mod, set())
                    fn_defs.append(f"def F_{d.name}({', '.join('a_' + p for p, _ in d.params)}):  # {d.span}\n"
                                   f"    return {body}")
                elif isinstance(d, A.ConstDecl):
                    code = self.coerce(self.expr(d.value, {}, mod, set()), d.type, d.value)
                    const_defs.append((d.name, code, self.const_deps(d.value)))
                elif isinstance(d, A.FactsDecl):
                    facts_defs.append((d.name, f"lambda: {self.facts_code(d.facts, mod)}"))
                elif isinstance(d, A.TestDecl):
                    fname, code = self.compile_test(mod, d, src)
                    tests_out.append((d, mod, fname, code, f"{d.span}"))
        self.check_judgments(rules_out)
        self.check_judgment_influence()
        self.counter_lint()
        self.derivation_lint()
        errors = [d for d in self.diags if d.severity == "error"]
        if errors:
            raise CheckFailed(self.diags)
        return self.emit(rules_out, tests_out, fn_defs, const_defs, facts_defs)

    def const_deps(self, e):
        out = set()
        stack = [e]
        while stack:
            x = stack.pop()
            if isinstance(x, A.Name) and x.id in self.consts:
                out.add(x.id)
            for v in vars(x).values() if hasattr(x, "__dict__") else []:
                if isinstance(v, A.Expr):
                    stack.append(v)
                elif isinstance(v, list):
                    stack.extend(i for i in v if isinstance(i, A.Expr))
                    stack.extend(p for i in v if isinstance(i, tuple) for p in i if isinstance(p, A.Expr))
        return out

    def config_focus(self):
        eng = self.proj.config.get("engine", {})
        if "focus" in eng:
            focus = [m.replace(".", "__") for m in eng["focus"]]
            for m in focus:
                if m not in self.modules:
                    self.err("P0210", f"predicate.toml: focus names unknown module `{m}`", None)
            return focus
        ruled = [m for m in self.modules if any(k[0] == m for k in self.rules)]
        return [m for m in DEFAULT_FOCUS if m in ruled] + [m for m in ruled if m not in DEFAULT_FOCUS]

    def emit(self, rules_out, tests_out, fn_defs, const_defs, facts_defs) -> str:
        h = hashlib.sha256()
        for p in sorted(self.proj.sources):
            h.update(p.encode() + b"\0" + self.proj.sources[p].encode())
        ir = h.hexdigest()
        L = []
        w = L.append
        w(f"# GENERATED by predicate build; ir sha256:{ir[:12]}…; do not edit")
        w("import os as _os, sys as _sys")
        w("from predicate.runtime import engine as _e, ops as _o, values as _v")
        w("")
        w("ROOT = _os.environ.get('PREDICATE_ROOT') or _os.path.abspath(_os.path.join(_os.path.dirname(__file__), '..', '..', '..', '..'))")
        mods = sorted({m for _, m in self.externs.values()})
        for i, m in enumerate(mods):
            w(f"_x{i} = _e.load_extern(ROOT, {pystr(m)})")
        w("")
        w("# ---- extern python functions (results frozen into .pred values)")
        for name, (sig, m) in self.externs.items():
            i = mods.index(m)
            w(f"def X_{name}(*args):\n    return _v.freeze(_x{i}.{name}(*args))")
        w("")
        w("# ---- in-language functions and predicates")
        L.extend(fn_defs)
        w("")
        w("# ---- constants")
        done = set()
        pending = list(const_defs)
        while pending:
            progress = False
            for item in list(pending):
                name, code, deps = item
                if deps <= done | {name}:
                    w(f"C_{name} = {code}")
                    done.add(name)
                    pending.remove(item)
                    progress = True
            if not progress:
                self.err("P0216", "constants depend on each other cyclically", None)
                raise CheckFailed(self.diags)
        w("")
        w("# ---- templates")
        w("TEMPLATES = [")
        for t in self.templates.values():
            if t.std:
                continue
            defaults = "{" + ", ".join(
                f"{pystr(s)}: lambda: {self.coerce(self.expr(e, {}, t.module, set()), t.slots[s], e)}"
                for s, e in t.defaults.items()) + "}"
            required = {s for s in t.slots if s not in t.defaults}
            types = {s: (ty.name + ("?" if ty.optional else "")) for s, ty in t.slots.items()
                     if ty is not None and not ty.args}
            normalizations = {s: sp for s, ty in t.slots.items()
                              if (sp := normalization_spec(ty, top=True)) is not None}
            w(f"    _e.Template({pystr(t.name)}, {pystr(t.kind)}, {t.flows!r}, {list(t.slots)!r}, "
              f"defaults={defaults}, required={required or set()!r}, key={t.key!r}, types={types!r}, "
              f"normalizations={normalizations!r}),")
        w("]")
        w("")
        w("MODULES = [")
        for m, info in self.modules.items():
            w(f"    _e.Module({pystr(m)}, {pystr(info['strategy'])}, {info['auto_focus']}),")
        w("]")
        w("")
        w("# ---- compiled expressions (alpha/beta tests evaluated by CLIPS through pred_test)")
        w("EXPRS = [")
        for i, (code, src) in enumerate(self.exprs):
            w(f"    {code},  # {i}: {src}")
        w("]")
        w("")
        w("# ---- rule then-blocks: pure functions returning actions")
        for r in rules_out:
            w(r["rhs_src"])
        w("")
        w("RULES = [")
        for r in rules_out:
            w(f"    _e.Rule({r['idx']}, {pystr(r['module'])}, {pystr(r['name'])},\n"
              f"            {pystr(r['clips'])},\n"
              f"            {r['rhs']}, {r['args']!r}, shadow={r['shadow']}, src={pystr(r['src'])}),")
        w("]")
        w("")
        w("FACTS = [")
        for name, code in facts_defs:
            w(f"    ({pystr(name)}, {code}),")
        w("]")
        w("")
        w("JUDGMENTS = {")
        for j in self.judgments.values():
            w(f"    {pystr(j.name)}: _e.Judgment({pystr(j.name)}, {pystr(j.jkind)}, {j.options!r}, "
              f"{pystr(j.items.get('question', ''))}, {pystr(j.items.get('abstain', 'ignore'))}, "
              f"{j.items.get('calibration')!r}, {j.items.get('backend')!r}, "
              f"collect={j.items.get('collect')!r}, permute={j.items.get('permute', 0)!r}),")
        w("}")
        w("")
        w("# ---- tests")
        for d, mod, fname, code, src in tests_out:
            w(code)
        w("TESTS = [")
        for d, mod, fname, code, src in tests_out:
            w(f"    _e.TestCase({pystr(d.name)}, {pystr(mod)}, {fname}, {d.is_pred}, {pystr(src)}),")
        w("]")
        w("")
        eng = self.proj.config.get("engine", {})
        focus = self.config_focus()
        name = self.proj.config.get("project", {}).get("name", os.path.basename(self.proj.root))
        w(f"PROGRAM = _e.Program({pystr(name)}, ROOT, TEMPLATES, MODULES, RULES, EXPRS, FACTS, JUDGMENTS,")
        w(f"                     focus={focus!r}, budget={int(eng.get('budget', 100000))}, tests=TESTS, "
          f"ir_hash={pystr(ir)})")
        return "\n".join(L) + "\n"


def _replace(tmp: str, path: str, code: str, attempts: int = 100) -> None:
    """os.replace, tolerating Windows' refusal to replace a file another process has open.

    Concurrent builds of one project write the same code, so a target that already holds
    it is as good as the replacement. Elsewhere os.replace succeeds on the first try.
    """
    for _ in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            try:
                with open(path, encoding="utf-8") as f:
                    if f.read() == code:
                        os.remove(tmp)
                        return
            except OSError:
                pass
            time.sleep(0.02)
    os.replace(tmp, path)


def build(root: str, out: str | None = None) -> tuple[str, list[Diagnostic]]:
    """Compile a project; write predicate_gen/__init__.py. Returns (path, warnings)."""
    proj = load_project(root)
    c = Compiler(proj)
    code = c.compile()
    out = out or os.path.join(proj.root, ".predicate", "build", "python")
    pkg = os.path.join(out, "predicate_gen")
    os.makedirs(pkg, exist_ok=True)
    path = os.path.join(pkg, "__init__.py")
    try:
        with open(path, encoding="utf-8") as f:
            unchanged = f.read() == code
    except OSError:
        unchanged = False
    if not unchanged:
        # write aside and rename: another process importing the module (several clients
        # starting at once) sees the old file or the new one, never a truncated one
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(code)
        _replace(tmp, path, code)
    return path, c.diags, proj


def load_program(gen_path: str, root: str):
    """Import a generated module and return its PROGRAM."""
    import importlib.util
    os.environ["PREDICATE_ROOT"] = os.path.abspath(root)
    name = f"predicate_gen_{hashlib.md5(gen_path.encode()).hexdigest()[:8]}"
    spec = importlib.util.spec_from_file_location(name, gen_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PROGRAM
