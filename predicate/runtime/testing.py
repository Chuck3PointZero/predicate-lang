# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Runs `test` and `test pred` blocks (spec §11) against fresh engines."""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass

from .engine import SEVERITY_KINDS, UNDEFINED, Engine, PredRuntimeError, combine
from .values import Undefined, show


class TestFailure(AssertionError):
    pass


class T:
    """The object generated test functions drive. One fresh engine per test."""

    def __init__(self, program):
        self.p = program
        self._engine = None
        self.only = False
        self.last = None              # RunResult of last run/hook
        self.last_verdict = None
        self.last_decisions = []
        self.before = []              # facts before last step
        self._after = None            # facts when the previous step finished
        self.total_fired = 0

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = Engine(self.p, initial_facts=not self.only)
        return self._engine

    # ---------------------------------------------------------- statements
    def _snapshot_start(self):
        if self._after is None:
            self._after = []

    def given(self, facts, only=False):
        if only:
            if self._engine is not None:
                raise TestFailure("`given only` must come before anything that starts the engine")
            self.only = True
        for t, s in facts:
            self.engine.assert_fact(t, s)

    def _step(self, fn):
        # "before the last step" = since the previous run/hook finished, so changes made by
        # assert/retract statements in between (and their truth-maintenance effects) count.
        self.before = self._after if self._after is not None else []
        res = fn()
        self._after = self.engine.facts()
        self.total_fired += len(res.run.fired if hasattr(res, "run") else res.fired)
        return res

    def run(self, budget=None):
        res = self._step(lambda: self.engine.run(budget))
        self.last = res
        self.last_decisions = self.engine.decisions()
        self.last_verdict = combine(self.last_decisions)

    def hook(self, name, facts):
        res = self._step(lambda: self.engine.hook(name, facts, privileged=True))
        self.last = res.run
        self.last_verdict = res.verdict
        self.last_decisions = res.decisions

    def assert_(self, t, s):
        self.engine.assert_fact(t, s)

    def retract(self, template, preds, text):
        hits = [f for f in self.engine.facts(template) if _match(f, preds)]
        if not hits:
            raise TestFailure(f"retract {text}: no matching fact")
        for f in hits:
            self.engine.retract(f)

    def judge(self, j, about, answer, conf):
        if answer == "abstain":
            slots = {"q": j, "about": about, "answer": None, "conf": 0.0, "status": "abstain"}
        else:
            slots = {"q": j, "about": about, "answer": answer, "conf": 1.0 if conf is None else conf,
                     "status": "answered"}
        self.engine.assert_fact("Judgment", slots)

    # ---------------------------------------------------------- expectations
    def _fired(self):
        if self.last is None:
            raise TestFailure("expect fired: nothing has run yet")
        return self.last.fired

    def expect_fired(self, refs):
        missing = [r for r in refs if r not in self._fired()]
        if missing:
            raise TestFailure(f"expected {', '.join(missing)} to fire; fired: {_list(self._fired())}")

    def expect_not_fired(self, refs):
        bad = [r for r in refs if r in self._fired()]
        if bad:
            raise TestFailure(f"expected {', '.join(bad)} not to fire")

    def expect_order(self, refs):
        fired = self._fired()
        pos = []
        for r in refs:
            if r not in fired:
                raise TestFailure(f"expect order: {r} did not fire; fired: {_list(fired)}")
            pos.append(fired.index(r))
        if pos != sorted(pos):
            raise TestFailure(f"expected order {', '.join(refs)}; fired: {_list(fired)}")

    def expect_fact(self, template, preds, text, negate=False):
        hits = [f for f in self.engine.facts(template) if _match(f, preds)]
        if negate and hits:
            raise TestFailure(f"{text}: found {hits[0]!r}")
        if not negate and not hits:
            have = self.engine.facts(template)
            raise TestFailure(f"{text}: no match; {template} facts present: "
                              f"{_list(map(repr, have)) if have else 'none'}")

    def expect_retracted(self, template, preds, text):
        now = {f.fact_id for f in self.engine.facts(template)}
        before = [f for f in self.before if f.template == template and _match(f, preds)]
        if not before:
            raise TestFailure(f"{text}: no such fact existed before the last step")
        if not any(f.fact_id not in now for f in before):
            raise TestFailure(f"{text}: still present")

    def expect_output(self, template, preds, text):
        outs = self.engine.step_outputs
        if not any(f.template == template and _match(f, preds) for f in outs):
            raise TestFailure(f"{text}: no match; outputs: {_list(map(repr, outs)) or 'none'}")

    def expect_verdict(self, verdict, rule=None):
        if self.last_verdict != verdict:
            why = [f"{d.template}({d.slots.get('rule', '')}: {d.slots.get('why', '')})"
                   for d in self.last_decisions if not d.shadow]
            raise TestFailure(f"expected verdict {verdict}, got {self.last_verdict}"
                              + (f"; decisions: {_list(why)}" if why else ""))
        if rule is not None:
            kinds = SEVERITY_KINDS.get(verdict, set())
            if not any(d.template in kinds and d.slots.get("rule") == rule and not d.shadow
                       for d in self.last_decisions):
                raise TestFailure(f"verdict {verdict} was not decided by rule {rule!r}")

    def expect_quiescent(self):
        if self.last is None or not self.last.quiescent:
            raise TestFailure("expected the last run to reach quiescence")

    def truth(self, fn, text):
        try:
            v = fn()
        except UNDEFINED as e:
            raise TestFailure(f"{text}: undefined ({e})") from None
        if v is not True:
            raise TestFailure(f"{text}: evaluated to {show(v)}")


def _match(f, preds):
    for slot, pred in preds:
        try:
            if not pred(f.slots.get(slot)):
                return False
        except UNDEFINED:
            return False
    return True


def _list(xs):
    xs = list(xs)
    return ", ".join(xs) if xs else "(none)"


@dataclass
class Outcome:
    test: object
    ok: bool
    message: str
    firings: int
    seconds: float


def run_tests(program, pattern: str | None = None, verbose=True) -> list[Outcome]:
    results = []
    for tc in program.tests:
        if pattern and pattern not in tc.name:
            continue
        t = T(program)
        start = time.perf_counter()
        try:
            tc.fn(t)
            ok, msg = True, ""
        except TestFailure as e:
            ok, msg = False, str(e)
        except PredRuntimeError as e:
            ok, msg = False, f"runtime error: {e}"
        except Exception as e:  # noqa: BLE001
            ok, msg = False, "internal error: " + "".join(
                traceback.format_exception_only(type(e), e)).strip()
        dt = time.perf_counter() - start
        results.append(Outcome(tc, ok, msg, t.total_fired, dt))
        if verbose:
            label = f"{tc.module}  {tc.name} "
            status = "ok" if ok else "FAILED"
            extra = f"  ({t.total_fired} firing{'s' if t.total_fired != 1 else ''}, {dt:.2f}s)" \
                if not tc.is_pred else ""
            print(f"  {label}{'.' * max(3, 60 - len(label))} {status}{extra}")
            if not ok:
                print(f"      {tc.src}: {msg}")
    if verbose:
        passed = sum(r.ok for r in results)
        print(f"{passed} passed · {len(results) - passed} failed")
    return results
