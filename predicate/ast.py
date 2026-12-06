# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""AST for the .pred language. Plain frozen-ish dataclasses; no behaviour."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import Span


# ---------------------------------------------------------------- types
@dataclass
class TypeRef:
    name: str
    args: list["TypeRef"] = field(default_factory=list)
    optional: bool = False

    def __str__(self):
        s = self.name + (f"[{', '.join(map(str, self.args))}]" if self.args else "")
        return s + ("?" if self.optional else "")


# ---------------------------------------------------------------- expressions
@dataclass
class Expr:
    span: Span


@dataclass
class Lit(Expr):
    value: Any
    type: str            # int float str bool none duration glob regex


@dataclass
class Interp(Expr):
    parts: list           # str | Expr


@dataclass
class Name(Expr):
    id: str


@dataclass
class Field(Expr):
    obj: Expr
    name: str


@dataclass
class Index(Expr):
    obj: Expr
    index: Expr


@dataclass
class Call(Expr):
    func: str
    args: list[Expr]


@dataclass
class Unary(Expr):
    op: str               # not | -
    operand: Expr


@dataclass
class Binary(Expr):
    op: str               # or and == != < <= > >= in notin contains notcontains under matches + - * / %
    left: Expr
    right: Expr


@dataclass
class ListLit(Expr):
    items: list[Expr]


@dataclass
class MapLit(Expr):
    pairs: list[tuple[Expr, Expr]]


@dataclass
class Comp(Expr):
    kind: str             # list | any | all | count
    elt: Expr
    var: str
    iter: Expr
    cond: Expr | None


@dataclass
class Cond(Expr):            # if c then a else b
    cond: Expr
    then: Expr
    orelse: Expr


@dataclass
class LetIn(Expr):           # let x = e, (a, b) = f in body
    bindings: list[tuple["Target", Expr]]
    body: Expr


@dataclass
class Fold(Expr):            # fold(xs, init, (acc, x) => body); acc/x may be tuple patterns
    iter: Expr
    init: Expr
    acc: "Target"
    var: "Target"
    body: Expr


@dataclass
class TupleLit(Expr):        # (a, b, c)
    items: list[Expr]


@dataclass
class Pos(Expr):             # t.0
    obj: Expr
    index: int


# A binding target: a name, `_`, or a (possibly nested) tuple pattern of targets.
Target = str | list


# ---------------------------------------------------------------- patterns
@dataclass
class TermTest:
    span: Span


@dataclass
class TVar(TermTest):        # identifier: variable, or constant test if it names a const
    name: str


@dataclass
class TWild(TermTest):
    pass


@dataclass
class TLit(TermTest):
    expr: Expr


@dataclass
class TOp(TermTest):         # == != < <= > >= in notin contains notcontains under matches
    op: str
    expr: Expr


@dataclass
class TList(TermTest):       # exact list
    items: list[Expr]


@dataclass
class Constraint:
    slot: str
    tests: list[TermTest]
    span: Span


@dataclass
class Pattern:
    template: str
    constraints: list[Constraint]
    span: Span


# ---------------------------------------------------------------- conditional elements
@dataclass
class CE:
    span: Span


@dataclass
class PatternCE(CE):
    bind: str | None
    pattern: Pattern


@dataclass
class NotCE(CE):
    items: list[CE]


@dataclass
class ExistsCE(CE):
    items: list[CE]


@dataclass
class ForallCE(CE):
    cond: Pattern
    then: Pattern


@dataclass
class AnyCE(CE):
    branches: list[list[CE]]


@dataclass
class CheckCE(CE):
    expr: Expr


@dataclass
class LetCE(CE):
    name: str
    expr: Expr


@dataclass
class JudgedCE(CE):
    bind: str | None
    judgment: str
    about: list[TermTest]
    abstained: bool
    op: str | None = None        # == | !=
    answer: str | None = None


# ---------------------------------------------------------------- actions
@dataclass
class FactLit:
    template: str
    slots: list[tuple[str, Expr]]
    span: Span


@dataclass
class Action:
    span: Span


@dataclass
class AssertA(Action):
    fact: FactLit
    keep: bool


@dataclass
class RetractA(Action):
    name: str


@dataclass
class ModifyA(Action):
    name: str
    slots: list[tuple[str, Expr]]


@dataclass
class FocusA(Action):
    modules: list[str]


@dataclass
class AskA(Action):
    judgment: str
    about: Expr
    state: Expr | None


@dataclass
class HaltA(Action):
    reason: Expr | None


@dataclass
class ForA(Action):
    var: str
    iter: Expr
    body: list[Action]


@dataclass
class IfA(Action):
    cond: Expr
    then: list[Action]
    orelse: list[Action]


# ---------------------------------------------------------------- declarations
@dataclass
class Annotation:
    name: str
    args: list[Any]
    span: Span


@dataclass
class Decl:
    span: Span
    module: str = field(default="", kw_only=True)
    doc: str | None = field(default=None, kw_only=True)


@dataclass
class ModuleDecl(Decl):
    name: str
    options: dict[str, Expr]


@dataclass
class UseDecl(Decl):
    target: str
    names: list[str] | None      # None = all


@dataclass
class Sig:
    kind: str                    # fn | pred
    name: str
    params: list[tuple[str, TypeRef]]
    ret: TypeRef | None
    span: Span


@dataclass
class ExternDecl(Decl):
    pymodule: str
    sigs: list[Sig]


@dataclass
class ConstDecl(Decl):
    name: str
    type: TypeRef
    value: Expr
    annotations: list[Annotation]


@dataclass
class EnumDecl(Decl):
    name: str
    members: list[str]


@dataclass
class SlotDecl:
    name: str
    type: TypeRef
    default: Expr | None
    span: Span


@dataclass
class TemplateDecl(Decl):
    name: str
    kind: str                    # event | state
    flows: list[str]
    slots: list[SlotDecl]
    key: list[str] | None
    annotations: list[Annotation]


@dataclass
class FactsDecl(Decl):
    name: str
    annotations: list[Annotation]
    facts: list[FactLit]


@dataclass
class FnDecl(Decl):
    kind: str                    # fn | pred
    name: str
    params: list[tuple[str, TypeRef]]
    ret: TypeRef
    body: Expr
    annotations: list[Annotation]


@dataclass
class JudgmentDecl(Decl):
    name: str
    annotations: list[Annotation]
    jkind: str                   # yesno | choice | score
    options: list[str]
    items: dict[str, Any]


@dataclass
class RuleDecl(Decl):
    name: str
    annotations: list[Annotation]
    salience: int | str | None
    when: list[CE]
    then: list[Action]


# ---------------------------------------------------------------- tests
@dataclass
class TestStmt:
    span: Span


@dataclass
class GivenS(TestStmt):
    only: bool
    facts: list[FactLit]


@dataclass
class HookS(TestStmt):
    name: str
    facts: list[FactLit]


@dataclass
class JudgeS(TestStmt):
    judgment: str
    about: Expr
    answer: str                  # option name or "abstain"
    conf: float | None


@dataclass
class AssertS(TestStmt):
    fact: FactLit


@dataclass
class RetractS(TestStmt):
    pattern: Pattern


@dataclass
class RunS(TestStmt):
    budget: int | None


@dataclass
class ExpectS(TestStmt):
    kind: str                    # fired notfired order fact nofact retracted verdict output quiescent
    rules: list[str] = field(default_factory=list)
    pattern: Pattern | None = None
    verdict: str | None = None
    rule: str | None = None


@dataclass
class ExprS(TestStmt):
    expr: Expr


@dataclass
class TestDecl(Decl):
    name: str
    is_pred: bool
    stmts: list[TestStmt]


@dataclass
class SourceFile:
    path: str
    module: str
    decls: list[Decl]
