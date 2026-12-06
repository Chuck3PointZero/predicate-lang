# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Recursive-descent parser for .pred (spec §4)."""
from __future__ import annotations

import os

from . import ast as A
from .errors import PredError
from .lexer import Token, lex

CMP_OPS = ("==", "!=", "<", "<=", ">", ">=")
TERM_STOP = {"in", "not", "contains", "under", "matches"}


def unescape(s: str) -> str:
    out, i = [], 0
    table = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "{": "{", "}": "}"}
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append(table.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


class Parser:
    def __init__(self, src: str, file: str):
        self.file = file
        self.toks, self.docs = lex(src, file)
        self.i = 0
        self.no_in = 0          # >0 while parsing a `let … in` binding: a top-level `in` ends it
        self.module = os.path.basename(file).split(".")[0]

    # ------------------------------------------------------------ helpers
    @property
    def tok(self) -> Token:
        return self.toks[self.i]

    def peek(self, k=1) -> Token:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def advance(self) -> Token:
        t = self.toks[self.i]
        self.i += 1
        return t

    def error(self, msg, tok=None, code="P0103", help=None):
        tok = tok or self.tok
        got = "end of file" if tok.kind == "EOF" else ("newline" if tok.kind == "NL" else repr(tok.value))
        raise PredError(code, f"{msg} (found {got})", tok.span, help=help)

    def expect_op(self, op) -> Token:
        if not self.tok.is_op(op):
            self.error(f"expected '{op}'")
        return self.advance()

    def expect_kw(self, kw) -> Token:
        if not self.tok.is_kw(kw):
            self.error(f"expected '{kw}'")
        return self.advance()

    def ident(self, what="identifier") -> str:
        if self.tok.kind != "IDENT":
            self.error(f"expected {what}")
        return self.advance().value

    def skip_nl(self):
        while self.tok.kind == "NL":
            self.i += 1

    def end_line(self):
        if self.tok.kind not in ("NL", "EOF") and not self.tok.is_op("}"):
            self.error("expected end of line")
        self.skip_nl()

    def doc_for(self, line):
        return self.docs.get(line - 1)

    # ------------------------------------------------------------ file
    def parse_file(self) -> A.SourceFile:
        decls = []
        self.skip_nl()
        if self.tok.is_kw("module"):
            decls.append(self.module_decl())
        self.skip_nl()
        while self.tok.kind != "EOF":
            d = self.top_decl()
            d.module = self.module
            decls.append(d)
            self.skip_nl()
        for d in decls:
            d.module = self.module
        return A.SourceFile(self.file, self.module, decls)

    def module_decl(self):
        t = self.advance()
        name = self.dotted()
        opts = {}
        if self.tok.is_op("("):
            self.advance()
            while True:
                k = self.ident("option name")
                self.expect_op(":")
                opts[k] = self.expr()
                if self.tok.is_op(","):
                    self.advance()
                    continue
                break
            self.expect_op(")")
        self.end_line()
        self.module = name.replace(".", "__")
        return A.ModuleDecl(t.span, name, opts)

    def dotted(self) -> str:
        parts = [self.ident("module name")]
        while self.tok.is_op(".") and self.peek().kind == "IDENT":
            self.advance()
            parts.append(self.advance().value)
        return ".".join(parts)

    def top_decl(self):
        t = self.tok
        doc = self.doc_for(t.span.line)
        if t.kind != "IDENT":
            self.error("expected a declaration")
        kw = t.value
        fn = {
            "use": self.use_decl, "extern": self.extern_decl, "const": self.const_decl,
            "enum": self.enum_decl, "template": self.template_decl, "facts": self.facts_decl,
            "fn": self.fn_decl, "pred": self.fn_decl, "judgment": self.judgment_decl,
            "rule": self.rule_decl, "test": self.test_decl,
        }.get(kw)
        if fn is None:
            self.error("expected a declaration (use, extern, const, enum, template, facts, fn, pred, "
                       "judgment, rule, test)")
        d = fn()
        d.doc = doc
        return d

    # ------------------------------------------------------------ declarations
    def use_decl(self):
        t = self.advance()
        target = self.dotted()
        names = None
        if self.tok.is_op("."):
            self.advance()
            if self.tok.is_op("*"):
                self.advance()
            else:
                self.expect_op("{")
                names = self.ident_list()
                self.expect_op("}")
        if self.tok.is_kw("as"):
            self.error("`use … as` is not supported by this compiler", code="P0104")
        self.end_line()
        return A.UseDecl(t.span, target, names)

    def ident_list(self):
        out = [self.ident()]
        while self.tok.is_op(","):
            self.advance()
            self.skip_nl()
            out.append(self.ident())
        return out

    def extern_decl(self):
        t = self.advance()
        self.expect_kw("python")
        if self.tok.kind != "STRING":
            self.error("expected python module name string")
        mod = self.advance().value
        self.expect_op("{")
        self.skip_nl()
        sigs = []
        while not self.tok.is_op("}"):
            st = self.tok
            kind = self.ident()
            if kind not in ("fn", "pred"):
                self.error("expected 'fn' or 'pred'", st)
            name = self.ident()
            params = self.params()
            ret = None
            if kind == "fn":
                self.expect_op("->")
                ret = self.type_ref()
            else:
                ret = A.TypeRef("bool")
            sigs.append(A.Sig(kind, name, params, ret, st.span))
            self.end_line()
        self.expect_op("}")
        self.end_line()
        return A.ExternDecl(t.span, mod, sigs)

    def params(self):
        self.expect_op("(")
        out = []
        while not self.tok.is_op(")"):
            n = self.ident("parameter name")
            self.expect_op(":")
            out.append((n, self.type_ref()))
            if self.tok.is_op(","):
                self.advance()
        self.expect_op(")")
        return out

    def type_ref(self):
        name = self.ident("type")
        args = []
        if self.tok.is_op("["):
            self.advance()
            args.append(self.type_ref())
            while self.tok.is_op(","):
                self.advance()
                args.append(self.type_ref())
            self.expect_op("]")
        opt = False
        if self.tok.is_op("?"):
            self.advance()
            opt = True
        return A.TypeRef(name, args, opt)

    def annotations(self):
        anns = []
        while self.tok.is_op("@"):
            t = self.advance()
            name = self.ident("annotation name")
            args = []
            if self.tok.is_op("("):
                self.advance()
                while not self.tok.is_op(")"):
                    e = self.expr()
                    if isinstance(e, A.Name):
                        args.append(e.id)
                    elif isinstance(e, A.Lit):
                        args.append(e.value)
                    elif isinstance(e, A.Interp) and all(isinstance(p, str) for p in e.parts):
                        args.append("".join(e.parts))
                    else:
                        args.append(e)
                    if self.tok.is_op(","):
                        self.advance()
                self.expect_op(")")
            anns.append(A.Annotation(name, args, t.span))
        return anns

    def const_decl(self):
        t = self.advance()
        name = self.ident("constant name")
        self.expect_op(":")
        ty = self.type_ref()
        self.expect_op("=")
        val = self.expr()
        anns = self.annotations()
        self.end_line()
        return A.ConstDecl(t.span, name, ty, val, anns)

    def enum_decl(self):
        t = self.advance()
        name = self.ident()
        self.expect_op("{")
        self.skip_nl()
        members = self.ident_list()
        self.skip_nl()
        self.expect_op("}")
        self.end_line()
        return A.EnumDecl(t.span, name, members)

    def template_decl(self):
        t = self.advance()
        name = self.ident("template name")
        self.expect_op(":")
        kind = self.ident("template kind")
        if kind not in ("event", "state"):
            self.error("template kind must be 'event' or 'state'")
        flows = []
        while self.tok.is_op(","):
            self.advance()
            f = self.ident("flow")
            if f not in ("input", "output"):
                self.error("flow must be 'input' or 'output'")
            flows.append(f)
        anns = self.annotations()
        self.expect_op("{")
        self.skip_nl()
        slots, key = [], None
        while not self.tok.is_op("}"):
            st = self.tok
            if self.tok.is_kw("key") and self.peek().is_op("("):
                self.advance()
                self.expect_op("(")
                key = self.ident_list()
                self.expect_op(")")
            else:
                n = self.ident("slot name")
                self.expect_op(":")
                ty = self.type_ref()
                default = None
                if self.tok.is_op("="):
                    self.advance()
                    default = self.expr()
                slots.append(A.SlotDecl(n, ty, default, st.span))
            if self.tok.is_op(","):
                self.advance()
            self.skip_nl()
        self.expect_op("}")
        self.end_line()
        return A.TemplateDecl(t.span, name, kind, flows, slots, key, anns)

    def facts_decl(self):
        t = self.advance()
        name = self.ident()
        anns = self.annotations()
        self.expect_op("{")
        self.skip_nl()
        facts = []
        while not self.tok.is_op("}"):
            facts.append(self.fact_lit())
            self.skip_nl()
        self.expect_op("}")
        self.end_line()
        return A.FactsDecl(t.span, name, anns, facts)

    def fact_lit(self):
        t = self.tok
        name = self.ident("template name")
        open_tok = self.expect_op("(")
        slots = []
        while not self.tok.is_op(")"):
            self.unclosed(open_tok)
            s = self.ident("slot name")
            self.expect_op(":")
            slots.append((s, self.expr()))
            if self.tok.is_op(","):
                self.advance()
            elif not self.tok.is_op(")"):
                self.error("expected ',' or ')'")
        self.expect_op(")")
        return A.FactLit(name, slots, t.span)

    def fn_decl(self):
        t = self.advance()
        kind = t.value
        name = self.ident("function name")
        params = self.params()
        if kind == "fn":
            self.expect_op("->")
            ret = self.type_ref()
        else:
            ret = A.TypeRef("bool")
        self.expect_op("=")
        self.skip_nl()
        body = self.expr()
        anns = self.annotations()
        self.end_line()
        return A.FnDecl(t.span, kind, name, params, ret, body, anns)

    def judgment_decl(self):
        t = self.advance()
        name = self.ident()
        anns = self.annotations()
        self.expect_op(":")
        jk = self.ident("judgment kind")
        options = []
        if jk == "yesno":
            options = ["yes", "no"]
        elif jk == "choice":
            self.expect_op("[")
            options = self.ident_list()
            self.expect_op("]")
        elif jk == "score":
            self.expect_op("[")
            lo = self.advance().value
            self.expect_op("..")
            hi = self.advance().value
            self.expect_op("]")
            options = [str(v) for v in range(lo, hi + 1)]
        else:
            self.error("judgment kind must be yesno, choice[…], or score[a..b]")
        self.expect_op("{")
        self.skip_nl()
        items = {}
        while not self.tok.is_op("}"):
            k = self.ident("judgment item")
            if k in ("question", "backend", "calibration"):
                items[k] = self.advance().value
            elif k == "state":
                self.expect_op("{")
                self.skip_nl()
                slots = []
                while not self.tok.is_op("}"):
                    st = self.tok
                    n = self.ident()
                    self.expect_op(":")
                    slots.append(A.SlotDecl(n, self.type_ref(), None, st.span))
                    self.skip_nl()
                self.expect_op("}")
                items["state"] = slots
            elif k == "collect":
                self.expect_kw("python")
                items["collect"] = self.advance().value
            elif k == "abstain":
                items["abstain"] = self.ident()
            elif k == "may_block":
                items["may_block"] = self.ident()
            elif k == "permute":
                items["permute"] = self.advance().value
            else:
                self.error(f"unknown judgment item '{k}'")
            self.end_line()
        self.expect_op("}")
        self.end_line()
        return A.JudgmentDecl(t.span, name, anns, jk, options, items)

    # ------------------------------------------------------------ rules
    def rule_decl(self):
        t = self.advance()
        name = self.ident("rule name")
        anns = self.annotations()
        self.end_line()
        sal = None
        if self.tok.is_kw("salience"):
            self.advance()
            neg = False
            if self.tok.is_op("-"):
                self.advance()
                neg = True
            v = self.advance()
            if v.kind == "INT":
                sal = -v.value if neg else v.value
            elif v.kind == "IDENT" and not neg:
                sal = v.value
            else:
                self.error("expected salience number or band name", v)
            self.end_line()
        self.expect_kw("when")
        self.end_line()
        when = self.ce_block(("then",))
        self.expect_kw("then")
        self.end_line()
        then = self.action_block(("end",))
        self.expect_kw("end")
        self.end_line()
        return A.RuleDecl(t.span, name, anns, sal, when, then)

    def ce_block(self, stop_kws=(), stop_brace=False):
        out = []
        self.skip_nl()
        while True:
            if stop_brace and self.tok.is_op("}"):
                break
            if self.tok.kind == "EOF" or (self.tok.kind == "IDENT" and self.tok.value in stop_kws
                                          and not self.peek().is_op("=", "(")):
                break
            out.append(self.ce())
            self.end_line()
        return out

    def braced_ces(self):
        self.expect_op("{")
        items = self.ce_block(stop_brace=True)
        self.expect_op("}")
        return items

    def ce(self):
        t = self.tok
        if t.is_kw("not") and not self.peek().is_op("="):
            self.advance()
            if self.tok.is_op("{"):
                return A.NotCE(t.span, self.braced_ces())
            p = self.pattern()
            return A.NotCE(t.span, [A.PatternCE(p.span, None, p)])
        if t.is_kw("exists"):
            self.advance()
            if self.tok.is_op("{"):
                return A.ExistsCE(t.span, self.braced_ces())
            p = self.pattern()
            return A.ExistsCE(t.span, [A.PatternCE(p.span, None, p)])
        if t.is_kw("forall"):
            self.advance()
            a = self.pattern()
            self.expect_op("=>")
            b = self.pattern()
            return A.ForallCE(t.span, a, b)
        if t.is_kw("any") and self.peek().is_op("{"):
            self.advance()
            branches = [self.braced_ces()]
            while self.tok.is_kw("or"):
                self.advance()
                branches.append(self.braced_ces())
            return A.AnyCE(t.span, branches)
        if t.is_kw("check"):
            self.advance()
            return A.CheckCE(t.span, self.expr())
        if t.is_kw("let"):
            self.advance()
            n = self.ident()
            self.expect_op("=")
            return A.LetCE(t.span, n, self.expr())
        bind = None
        if t.kind == "IDENT" and self.peek().is_op("="):
            bind = self.advance().value
            self.advance()
        if self.tok.is_kw("judged", "abstained"):
            return self.judged(bind, t)
        p = self.pattern()
        return A.PatternCE(t.span, bind, p)

    def judged(self, bind, t):
        kw = self.advance().value
        j = self.ident("judgment name")
        self.expect_op("(")
        self.expect_kw("about")
        self.expect_op(":")
        tests = self.slot_test()
        self.expect_op(")")
        if kw == "abstained":
            return A.JudgedCE(t.span, bind, j, tests, True)
        if not self.tok.is_op("==", "!="):
            self.error("expected '==' or '!=' after judged …")
        op = self.advance().value
        ans = self.advance()
        return A.JudgedCE(t.span, bind, j, tests, False, op, str(ans.value))

    def unclosed(self, open_tok):
        """Block keywords inside parentheses almost always mean a missing ')'."""
        if self.tok.is_kw("when", "then", "end", "rule", "test") and not self.peek().is_op(":"):
            self.error("missing ')'", help=f"the '(' at line {open_tok.span.line}, column "
                       f"{open_tok.span.col} is never closed", code="P0106")

    def pattern(self):
        t = self.tok
        name = self.ident("template name")
        open_tok = self.expect_op("(")
        cons = []
        while not self.tok.is_op(")"):
            self.unclosed(open_tok)
            st = self.tok
            s = self.ident("slot name")
            self.expect_op(":")
            cons.append(A.Constraint(s, self.slot_test(), st.span))
            if self.tok.is_op(","):
                self.advance()
            elif not self.tok.is_op(")"):
                self.error("expected ',' or ')'")
        self.expect_op(")")
        return A.Pattern(name, cons, t.span)

    def slot_test(self):
        tests = [self.term_test()]
        while self.tok.is_op("&"):
            self.advance()
            tests.append(self.term_test())
        return tests

    def term_test(self):
        t = self.tok
        if t.kind == "IDENT" and t.value == "_":
            self.advance()
            return A.TWild(t.span)
        if t.is_op(*CMP_OPS):
            self.advance()
            return A.TOp(t.span, t.value, self.add_expr())
        if t.is_kw("not") and self.peek().is_kw("in", "contains"):
            self.advance()
            op = "not" + self.advance().value
            return A.TOp(t.span, op, self.add_expr())
        if t.is_kw("in", "contains", "under", "matches"):
            self.advance()
            return A.TOp(t.span, t.value, self.add_expr())
        if t.is_op("["):
            self.advance()
            items = []
            while not self.tok.is_op("]"):
                items.append(self.expr())
                if self.tok.is_op(","):
                    self.advance()
            self.expect_op("]")
            return A.TList(t.span, items)
        if t.kind == "IDENT" and t.value not in ("true", "false", "none"):
            if self.peek().is_op("(", "[", "."):
                self.error("a slot test cannot be a bare expression", self.peek(),
                           help=f"compare explicitly: `slot: == {t.value}…`", code="P0107")
            self.advance()
            return A.TVar(t.span, t.value)
        return A.TLit(t.span, self.unary())

    # ------------------------------------------------------------ actions
    def action_block(self, stop_kws=(), stop_brace=False):
        out = []
        self.skip_nl()
        while True:
            if stop_brace and self.tok.is_op("}"):
                break
            if self.tok.kind == "EOF" or (self.tok.kind == "IDENT" and self.tok.value in stop_kws):
                break
            out.append(self.action())
            self.end_line()
        return out

    def braced_actions(self):
        self.expect_op("{")
        acts = self.action_block(stop_brace=True)
        self.expect_op("}")
        return acts

    def action(self):
        t = self.tok
        kw = t.value if t.kind == "IDENT" else None
        if kw == "assert":
            self.advance()
            f = self.fact_lit()
            keep = False
            if self.tok.is_kw("keep"):
                self.advance()
                keep = True
            return A.AssertA(t.span, f, keep)
        if kw == "retract":
            self.advance()
            return A.RetractA(t.span, self.ident("fact variable"))
        if kw == "modify":
            self.advance()
            n = self.ident("fact variable")
            self.expect_op("(")
            slots = []
            while not self.tok.is_op(")"):
                s = self.ident("slot name")
                self.expect_op(":")
                slots.append((s, self.expr()))
                if self.tok.is_op(","):
                    self.advance()
            self.expect_op(")")
            return A.ModifyA(t.span, n, slots)
        if kw == "focus":
            self.advance()
            mods = [self.dotted()]
            while self.tok.is_op(","):
                self.advance()
                mods.append(self.dotted())
            return A.FocusA(t.span, mods)
        if kw == "ask":
            self.advance()
            j = self.ident("judgment name")
            self.expect_op("(")
            self.expect_kw("about")
            self.expect_op(":")
            about = self.expr()
            state = None
            if self.tok.is_op(","):
                self.advance()
                self.expect_kw("state")
                self.expect_op(":")
                state = self.expr()
            self.expect_op(")")
            return A.AskA(t.span, j, about, state)
        if kw == "halt":
            self.advance()
            reason = None
            if self.tok.kind not in ("NL", "EOF") and not self.tok.is_op("}"):
                reason = self.expr()
            return A.HaltA(t.span, reason)
        if kw == "for":
            self.advance()
            v = self.ident()
            self.expect_kw("in")
            it = self.expr()
            return A.ForA(t.span, v, it, self.braced_actions())
        if kw == "if":
            self.advance()
            cond = self.expr()
            then = self.braced_actions()
            orelse = []
            if self.tok.is_kw("else"):
                self.advance()
                orelse = self.braced_actions()
            return A.IfA(t.span, cond, then, orelse)
        self.error("expected an action (assert, retract, modify, focus, ask, halt, for, if)")

    # ------------------------------------------------------------ tests
    def test_decl(self):
        t = self.advance()
        if self.tok.is_kw("pred"):
            self.advance()
            name, is_pred = self.ident("predicate name"), True
        else:
            if self.tok.kind != "STRING":
                self.error("expected test name string")
            name, is_pred = unescape(self.advance().value), False
        self.expect_op("{")
        self.skip_nl()
        stmts = []
        while not self.tok.is_op("}"):
            stmts.append(self.test_stmt(is_pred))
            self.end_line()
        self.expect_op("}")
        self.end_line()
        return A.TestDecl(t.span, name, is_pred, stmts)

    def fact_block(self):
        self.expect_op("{")
        self.skip_nl()
        facts = []
        while not self.tok.is_op("}"):
            facts.append(self.fact_lit())
            self.skip_nl()
        self.expect_op("}")
        return facts

    def test_stmt(self, is_pred):
        t = self.tok
        if is_pred:
            return A.ExprS(t.span, self.expr())
        kw = t.value if t.kind == "IDENT" else None
        if kw == "given":
            self.advance()
            only = False
            if self.tok.is_kw("only"):
                self.advance()
                only = True
            return A.GivenS(t.span, only, self.fact_block())
        if kw == "hook":
            self.advance()
            parts = [self.ident("hook name")]
            while self.tok.is_op("-"):
                self.advance()
                parts.append(self.ident("hook name"))
            return A.HookS(t.span, "-".join(parts), self.fact_block())
        if kw == "judge":
            self.advance()
            j = self.ident()
            self.expect_op("(")
            self.expect_kw("about")
            self.expect_op(":")
            about = self.expr()
            self.expect_op(")")
            if self.tok.is_op("="):
                self.advance()
            ans = str(self.advance().value)
            conf = None
            if self.tok.is_kw("conf"):
                self.advance()
                conf = float(self.advance().value)
            return A.JudgeS(t.span, j, about, ans, conf)
        if kw == "assert":
            self.advance()
            return A.AssertS(t.span, self.fact_lit())
        if kw == "retract":
            self.advance()
            return A.RetractS(t.span, self.pattern())
        if kw == "run":
            self.advance()
            budget = None
            if self.tok.is_kw("budget"):
                self.advance()
                budget = self.advance().value
            return A.RunS(t.span, budget)
        if kw == "expect":
            self.advance()
            return self.expectation(t)
        self.error("expected a test statement (given, hook, judge, assert, retract, run, expect)")

    def rule_refs(self):
        out = [self.dotted()]
        while self.tok.is_op(","):
            self.advance()
            out.append(self.dotted())
        return out

    def expectation(self, t):
        k = self.tok
        if k.is_kw("fired"):
            self.advance()
            return A.ExpectS(t.span, "fired", rules=self.rule_refs())
        if k.is_kw("not") and self.peek().is_kw("fired"):
            self.advance()
            self.advance()
            return A.ExpectS(t.span, "notfired", rules=self.rule_refs())
        if k.is_kw("order"):
            self.advance()
            return A.ExpectS(t.span, "order", rules=self.rule_refs())
        if k.is_kw("no") and self.peek().kind == "IDENT":
            self.advance()
            return A.ExpectS(t.span, "nofact", pattern=self.pattern())
        if k.is_kw("retracted"):
            self.advance()
            return A.ExpectS(t.span, "retracted", pattern=self.pattern())
        if k.is_kw("output") and self.peek().kind == "IDENT":
            self.advance()
            return A.ExpectS(t.span, "output", pattern=self.pattern())
        if k.is_kw("verdict"):
            self.advance()
            v = self.ident("verdict")
            rule = None
            if self.tok.is_kw("rule"):
                self.advance()
                rule = self.advance().value
            return A.ExpectS(t.span, "verdict", verdict=v, rule=rule)
        if k.is_kw("quiescent"):
            self.advance()
            return A.ExpectS(t.span, "quiescent")
        return A.ExpectS(t.span, "fact", pattern=self.pattern())

    # ------------------------------------------------------------ expressions
    def expr(self):
        return self.or_expr()

    def or_expr(self):
        left = self.and_expr()
        while self.tok.is_kw("or"):
            t = self.advance()
            left = A.Binary(t.span, "or", left, self.and_expr())
        return left

    def and_expr(self):
        left = self.not_expr()
        while self.tok.is_kw("and"):
            t = self.advance()
            left = A.Binary(t.span, "and", left, self.not_expr())
        return left

    def not_expr(self):
        if self.tok.is_kw("not"):
            t = self.advance()
            return A.Unary(t.span, "not", self.not_expr())
        return self.cmp_expr()

    def cmp_expr(self):
        left = self.mem_expr()
        if self.tok.is_op(*CMP_OPS):
            t = self.advance()
            left = A.Binary(t.span, t.value, left, self.mem_expr())
        return left

    def mem_expr(self):
        left = self.under_expr()
        t = self.tok
        if t.is_kw("in") and self.no_in:
            return left
        if t.is_kw("in", "contains"):
            self.advance()
            return A.Binary(t.span, t.value, left, self.under_expr())
        if t.is_kw("not") and self.peek().is_kw("in", "contains"):
            self.advance()
            op = "not" + self.advance().value
            return A.Binary(t.span, op, left, self.under_expr())
        return left

    def under_expr(self):
        left = self.match_expr()
        if self.tok.is_kw("under"):
            t = self.advance()
            left = A.Binary(t.span, "under", left, self.match_expr())
        return left

    def match_expr(self):
        left = self.add_expr()
        if self.tok.is_kw("matches"):
            t = self.advance()
            left = A.Binary(t.span, "matches", left, self.add_expr())
        return left

    def add_expr(self):
        left = self.mul_expr()
        while self.tok.is_op("+", "-"):
            t = self.advance()
            left = A.Binary(t.span, t.value, left, self.mul_expr())
        return left

    def mul_expr(self):
        left = self.unary()
        while self.tok.is_op("*", "/", "%"):
            t = self.advance()
            left = A.Binary(t.span, t.value, left, self.unary())
        return left

    def unary(self):
        if self.tok.is_op("-"):
            t = self.advance()
            e = self.unary()
            if isinstance(e, A.Lit) and e.type in ("int", "float", "duration"):
                return A.Lit(t.span, -e.value, e.type)
            return A.Unary(t.span, "-", e)
        return self.postfix()

    def postfix(self):
        e = self.primary()
        while True:
            if self.tok.is_op(".") and self.peek().kind == "IDENT":
                self.advance()
                n = self.advance()
                e = A.Field(n.span, e, n.value)
            elif self.tok.is_op(".") and self.peek().kind in ("INT", "FLOAT"):
                self.advance()
                n = self.advance()
                # `t.0.1` lexes as `t` `.` `0.1`: split it into two positions
                for part in (str(n.value).split(".") if n.kind == "FLOAT" else [str(n.value)]):
                    e = A.Pos(n.span, e, int(part))
            elif self.tok.is_op("["):
                t = self.advance()
                idx = self.expr()
                self.expect_op("]")
                e = A.Index(t.span, e, idx)
            else:
                return e

    def comp_tail(self, t, kind, elt, closer):
        self.expect_kw("for")
        var = self.ident()
        self.expect_kw("in")
        it = self.or_expr()
        cond = None
        if self.tok.is_kw("if"):
            self.advance()
            cond = self.or_expr()
        self.expect_op(closer)
        return A.Comp(t.span, kind, elt, var, it, cond)

    def primary(self):
        t = self.tok
        if t.kind == "INT":
            self.advance()
            return A.Lit(t.span, t.value, "int")
        if t.kind == "FLOAT":
            self.advance()
            return A.Lit(t.span, t.value, "float")
        if t.kind == "DURATION":
            self.advance()
            return A.Lit(t.span, t.value, "duration")
        if t.kind == "STRING":
            self.advance()
            return self.string_lit(t)
        if t.is_op("("):
            self.advance()
            saved, self.no_in = self.no_in, 0
            e = self.expr()
            if self.tok.is_op(","):                      # a tuple literal
                items = [e]
                while self.tok.is_op(","):
                    self.advance()
                    if self.tok.is_op(")"):
                        break
                    items.append(self.expr())
                e = A.TupleLit(t.span, items)
            self.no_in = saved
            self.expect_op(")")
            return e
        if t.is_kw("if"):
            self.advance()
            c = self.expr()
            self.expect_kw("then")
            a = self.expr()
            self.expect_kw("else")
            return A.Cond(t.span, c, a, self.expr())
        if t.is_kw("let"):
            self.advance()
            binds = []
            while True:
                n = self.target()
                self.expect_op("=")
                self.no_in += 1
                try:
                    binds.append((n, self.expr()))
                finally:
                    self.no_in -= 1
                if self.tok.is_op(","):
                    self.advance()
                    self.skip_nl()          # bindings may be listed one per line
                    continue
                break
            self.expect_kw("in")
            return A.LetIn(t.span, binds, self.expr())
        if t.kind == "IDENT" and t.value == "fold" and self.peek().is_op("("):
            self.advance()
            self.advance()
            saved, self.no_in = self.no_in, 0
            it = self.expr()
            self.expect_op(",")
            init = self.expr()
            self.expect_op(",")
            self.expect_op("(")
            acc = self.target()
            self.expect_op(",")
            var = self.target()
            self.expect_op(")")
            self.expect_op("=>")
            body = self.expr()
            self.no_in = saved
            self.expect_op(")")
            return A.Fold(t.span, it, init, acc, var, body)
        if t.is_op("["):
            self.advance()
            if self.tok.is_op("]"):
                self.advance()
                return A.ListLit(t.span, [])
            first = self.expr()
            if self.tok.is_kw("for"):
                return self.comp_tail(t, "list", first, "]")
            items = [first]
            while self.tok.is_op(","):
                self.advance()
                if self.tok.is_op("]"):
                    break
                items.append(self.expr())
            self.expect_op("]")
            return A.ListLit(t.span, items)
        if t.is_op("{"):
            self.advance()
            self.skip_nl()
            pairs = []
            while not self.tok.is_op("}"):
                k = self.expr()
                self.expect_op(":")
                self.skip_nl()
                pairs.append((k, self.expr()))
                self.skip_nl()
                if self.tok.is_op(","):
                    self.advance()
                    self.skip_nl()
            self.expect_op("}")
            return A.MapLit(t.span, pairs)
        if t.kind == "IDENT":
            if t.value in ("true", "false"):
                self.advance()
                return A.Lit(t.span, t.value == "true", "bool")
            if t.value == "none":
                self.advance()
                return A.Lit(t.span, None, "none")
            self.advance()
            if self.tok.is_op("("):
                self.advance()
                if t.value in ("any", "all", "count"):
                    first = self.expr()
                    if self.tok.is_kw("for"):
                        return self.comp_tail(t, t.value, first, ")")
                    args = [first]
                else:
                    args = []
                while not self.tok.is_op(")"):
                    args.append(self.expr())
                    if self.tok.is_op(","):
                        self.advance()
                    elif not self.tok.is_op(")"):
                        self.error("expected ',' or ')'")
                self.expect_op(")")
                return A.Call(t.span, t.value, args)
            return A.Name(t.span, t.value)
        self.error("expected an expression")

    def target(self):
        """A binding target: a name, `_`, or a tuple pattern `(a, (b, c), _)`."""
        if self.tok.is_op("("):
            self.advance()
            parts = [self.target()]
            while self.tok.is_op(","):
                self.advance()
                if self.tok.is_op(")"):
                    break
                parts.append(self.target())
            self.expect_op(")")
            return parts
        return self.ident("variable name or tuple pattern")

    def string_lit(self, t: Token):
        raw = t.value
        if t.skind == "r":
            return A.Lit(t.span, raw, "str")
        if t.skind in ("g", "re"):
            return A.Lit(t.span, unescape(raw), "glob" if t.skind == "g" else "regex")
        parts, buf, i = [], [], 0
        while i < len(raw):
            c = raw[i]
            if c == "\\" and i + 1 < len(raw):
                buf.append(raw[i:i + 2])
                i += 2
                continue
            if c == "{":
                j, depth = i + 1, 1
                while j < len(raw) and depth:
                    depth += {"{": 1, "}": -1}.get(raw[j], 0)
                    j += 1
                if depth:
                    raise PredError("P0105", "unterminated interpolation in string", t.span)
                if buf:
                    parts.append(unescape("".join(buf)))
                    buf = []
                sub = Parser(raw[i + 1:j - 1], t.span.file)
                for tok in sub.toks:
                    tok.span = t.span
                parts.append(sub.expr())
                i = j
                continue
            buf.append(c)
            i += 1
        if buf:
            parts.append(unescape("".join(buf)))
        if all(isinstance(p, str) for p in parts):
            return A.Lit(t.span, "".join(parts), "str")
        return A.Interp(t.span, parts)


def parse_file(path: str, src: str | None = None) -> A.SourceFile:
    if src is None:
        with open(path, encoding="utf-8") as f:
            src = f.read()
    return Parser(src, path).parse_file()
