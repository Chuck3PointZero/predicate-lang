# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The Predicate runtime: executes a compiled program on CLIPS (via clipspy).

CLIPS does the matching (Rete), the agenda, refraction, salience, the focus stack, and
truth maintenance (every rule's LHS is wrapped in `(logical …)`). Python does everything
the language defines on top: expression evaluation, actions, `keep`, per-module
strategies, firing budgets, verdicts, keys, judgments, and tracing.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable

import clips
from clips._clips import ffi as _ffi, lib as _lib

from ..stdlib import DECISIONS, STD_TEMPLATES
from .values import FALSE, INTERN, NIL, TRUE, FactRef, FactView, Undefined, decode, encode, freeze, show

def _patch_clipspy_fact_release():
    """Work around a clipspy 1.0.6 bug: `Fact.__del__` calls `ReleaseFact(env, fact)`, but
    CLIPS 6.4.2 declares `ReleaseFact(fact)`. The resulting TypeError is swallowed, so no
    fact handle is ever released, retracted facts are never freed, and every later CLIPS
    evaluation walks an ever-growing garbage list (quadratic slowdown)."""
    if len(_ffi.typeof(_lib.ReleaseFact).args) != 1:
        return

    def __del__(self):
        try:
            _lib.ReleaseFact(self._fact)
        except (AttributeError, TypeError):
            pass  # interpreter shutdown

    clips.facts.Fact.__del__ = __del__


_patch_clipspy_fact_release()

STRATEGY = {
    "recency": clips.Strategy.DEPTH,
    "breadth": clips.Strategy.BREADTH,
    "means_ends": clips.Strategy.MEA,
    "specificity": clips.Strategy.COMPLEXITY,
    "lex": clips.Strategy.LEX,
}


class PredRuntimeError(Exception):
    pass


# Only the language's explicit partial-value exception is undefined. Programming
# errors in builtins/externs must not silently remove a guard activation.
UNDEFINED = (Undefined,)


# ------------------------------------------------------------------ program description
@dataclass
class Template:
    name: str
    kind: str
    flows: list[str]
    slots: list[str]
    defaults: dict[str, Callable[[], Any]] = field(default_factory=dict)
    required: set[str] = field(default_factory=set)
    key: list[str] | None = None
    types: dict[str, str] = field(default_factory=dict)
    normalizations: dict[str, object] = field(default_factory=dict)

    @property
    def is_input(self):
        return "input" in self.flows

    @property
    def is_output(self):
        return "output" in self.flows

    def clips(self) -> str:
        extra = " (slot pred_shadow (default FALSE))" if self.name in DECISIONS else ""
        slots = "".join(f" (slot {s})" for s in self.slots)
        return f"(deftemplate MAIN::{self.name}{slots}{extra})"


@dataclass
class Module:
    name: str
    strategy: str = "recency"
    auto_focus: bool = False

    @property
    def clips_name(self):
        return clips_module(self.name)


def clips_module(name: str) -> str:
    return "pm_" + name.replace(".", "__")


@dataclass
class Rule:
    idx: int
    module: str
    name: str
    clips: str
    rhs: Callable[..., list]
    args: list[str]
    shadow: bool = False
    src: str = ""

    @property
    def ref(self):
        return f"{self.module}.{self.name}"


@dataclass
class Judgment:
    name: str
    kind: str
    options: list[str]
    question: str
    abstain: str
    calibration: str | None
    backend: str | None
    threshold: float | None = None
    collect: str | None = None
    permute: int = 0


@dataclass
class TestCase:
    name: str
    module: str
    fn: Callable
    is_pred: bool
    src: str


@dataclass
class Program:
    name: str
    root: str
    templates: list[Template]
    modules: list[Module]
    rules: list[Rule]
    exprs: list[Callable]
    facts: list[tuple[str, Callable[[], list]]]
    judgments: dict[str, Judgment]
    focus: list[str]
    budget: int
    tests: list[TestCase]
    ir_hash: str = ""

    def __post_init__(self):
        std = [Template(n, k, f, s) for n, (k, f, s) in STD_TEMPLATES.items()]
        names = {t.name for t in self.templates}
        self.templates = [t for t in std if t.name not in names] + self.templates
        self.tmap = {t.name: t for t in self.templates}
        self.mmap = {m.name: m for m in self.modules}
        for j in self.judgments.values():
            if j.calibration and j.threshold is None:
                path = os.path.join(self.root, j.calibration)
                try:
                    with open(path) as f:
                        j.threshold = float(json.load(f)["threshold"])
                except (OSError, KeyError, ValueError) as e:
                    raise PredRuntimeError(f"judgment {j.name}: cannot read threshold from "
                                           f"{j.calibration}: {e}") from None


# ------------------------------------------------------------------ results
@dataclass
class RunResult:
    fired: list[str]
    quiescent: bool
    halted: str | None
    budget_hit: bool


@dataclass
class HookResult:
    verdict: str
    decisions: list[FactView]
    outputs: list[FactView]
    advice: list[FactView]
    run: RunResult

    def as_json(self):
        return {
            "verdict": self.verdict,
            "decisions": [{"kind": d.template, **{k: show(v) if not isinstance(v, str) else v
                                                  for k, v in d.slots.items() if k != "event"}}
                          for d in self.decisions if d.template not in ("Advice", "Note")],
            "advice": [d.slots.get("why") for d in self.advice],
            "outputs": [repr(o) for o in self.outputs],
        }


_TYPE_OK = {
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "str": lambda v: isinstance(v, str),
    "path": lambda v: isinstance(v, str),
    "bool": lambda v: isinstance(v, bool),
}


def _check_type(t: "Template", slot: str, v):
    ty = t.types.get(slot)
    if ty is None:
        return
    if ty.endswith("?"):
        if v is None:
            return
        ty = ty[:-1]
    ok = _TYPE_OK.get(ty)
    if ok is not None and not ok(v):
        raise PredRuntimeError(f"{t.name}.{slot} has type {ty}; got {show(v)}")


def combine(decisions) -> str:
    kinds = {d.template for d in decisions if not d.shadow}
    if "Deny" in kinds:
        return "block"
    if kinds & {"Escalate", "RequireReview"}:
        return "escalate"
    if "Warn" in kinds:
        return "warn"
    return "allow"


SEVERITY_KINDS = {"block": {"Deny"}, "escalate": {"Escalate", "RequireReview"}, "warn": {"Warn"}}


# ------------------------------------------------------------------ engine
class Engine:
    CLEANUP_INTERVAL = 2000

    def __init__(self, program: Program, *, agent: str | None = None, roles=None,
                 initial_facts: bool = True, judge_backend=None, watch: bool = False,
                 trace_limit: int | None = 10000):
        self.p = program
        self._identity = object()  # fact indexes are local to this engine
        self._event_templates = tuple(t.name for t in program.templates if t.kind == "event")
        self.judge_backend = judge_backend
        self.watch = watch
        if trace_limit is not None and (not isinstance(trace_limit, int) or trace_limit < 0):
            raise ValueError("trace_limit must be a nonnegative integer or None")
        self.trace_limit = trace_limit
        self._cleanup_firings = 0
        self.env = env = clips.Environment()
        INTERN.engines.add(self)
        self.failure: str | None = None
        self.errors: list[str] = []
        self.notices: list[str] = []
        self._pending: list[tuple] = []
        self._halted: str | None = None
        self._facts: dict[int, Any] = {}
        self._templates: dict[str, Any] = {}
        self._keys: dict[tuple, Any] = {}
        self._strategy = None
        self._noloop: dict[int, int] = {}
        self._modifying = False  # native rematching must not reenter host mutation
        self._stack: list[str] = []             # mirror of the CLIPS focus stack (top first)       # fact id -> rule idx that last modified it
        self.trace: list[str] = []
        self.step_fired: list[str] = []
        self.step_outputs: list[FactView] = []

        env.define_function(self._test, "pred_test")
        env.define_function(self._fire, "pred_fire")
        env.define_function(self._thresh, "pred_thresh")
        env.define_function(self._noloop_ok, "pred_noloop")
        env.build("(defmodule MAIN (export ?ALL))")
        for t in program.templates:
            env.build(t.clips())
        for m in program.modules:
            env.build(f"(defmodule {m.clips_name} (import MAIN ?ALL))")
        for r in program.rules:
            try:
                env.build(r.clips)
            except clips.CLIPSError as e:
                raise PredRuntimeError(f"internal: CLIPS rejected {r.ref}: {e}\n{r.clips}") from None
        env.reset()
        if agent is not None:
            self.assert_fact("Self", {"agent": agent, "roles": tuple(roles or ())})
        if initial_facts:
            for _name, thunk in program.facts:
                for tname, slots in thunk():
                    self.assert_fact(tname, slots)

    # -------------------------------------------------------------- CLIPS callbacks
    def _decode_args(self, args):
        return [decode(a, self) for a in args]

    def _test(self, idx, *args):
        try:
            return bool(self.p.exprs[idx](*self._decode_args(args)))
        except UNDEFINED as e:
            self.notices.append(f"undefined expression #{idx}: {e}")
            return False
        except Exception as e:  # noqa: BLE001 - reported, never propagated into CLIPS
            self.errors.append(f"error evaluating expression #{idx}: {type(e).__name__}: {e}")
            return False

    def _thresh(self, jname, conf):
        j = self.p.judgments.get(str(jname))
        return j is not None and j.threshold is not None and float(conf) >= j.threshold

    def _noloop_ok(self, idx, *facts):
        return not any(self._noloop.get(f.index) == idx for f in facts)

    def _fire(self, idx, *args):
        rule = self.p.rules[idx]
        self.step_fired.append(rule.ref)
        if self.trace_limit != 0:
            self.trace.append(rule.ref)
            if self.trace_limit is not None and len(self.trace) > self.trace_limit:
                del self.trace[:len(self.trace) - self.trace_limit]
        if self.watch:
            print(f"  fire {rule.ref}")
        try:
            actions = rule.rhs(*self._decode_args(args))
        except UNDEFINED as e:
            self.notices.append(f"{rule.ref}: undefined value in then-block: {e}")
            return NIL
        except Exception as e:  # noqa: BLE001
            self.errors.append(f"{rule.ref}: {type(e).__name__}: {e}")
            return NIL
        for a in actions:
            if a[0] == "assert" and not a[3]:
                try:
                    self.assert_fact(a[1], a[2], shadow=rule.shadow)
                except PredRuntimeError as e:
                    self.errors.append(f"{rule.ref}: {e}")
            else:
                self._pending.append((a, rule))
        return NIL

    # -------------------------------------------------------------- facts
    def _complete(self, t: Template, slots: dict) -> dict:
        unknown = set(slots) - set(t.slots)
        if unknown:
            raise PredRuntimeError(f"{t.name} has no slot(s) {', '.join(sorted(unknown))}")
        out = {}
        for s in t.slots:
            if s in slots:
                out[s] = freeze(slots[s])
                _check_type(t, s, out[s])
            elif s in t.defaults:
                out[s] = freeze(t.defaults[s]())
            elif s in t.required:
                raise PredRuntimeError(f"{t.name}: missing required slot {s!r}")
            else:
                out[s] = None
        return out

    def assert_fact(self, tname: str, slots: dict, *, shadow: bool = False) -> FactView:
        self._check_mutation_reentry()
        t = self.p.tmap.get(tname)
        if t is None:
            raise PredRuntimeError(f"unknown template {tname}")
        vals = self._complete(t, slots)
        if t.key:
            k = (tname,) + tuple(vals[s] for s in t.key)
            old = self._keys.get(k)
            if old is not None and old.exists:
                view = FactView(old, self)
                if view.slots != vals:
                    raise PredRuntimeError(
                        f"key conflict: {tname} with key {k[1:]} already exists with different "
                        f"values; use modify")
        enc = {s: encode(v, self) for s, v in vals.items()}
        if tname in DECISIONS:
            enc["pred_shadow"] = TRUE if shadow else FALSE
        fact = self.env.find_template(tname).assert_fact(**enc)
        self._facts[fact.index] = fact
        if t.key:
            self._keys[(tname,) + tuple(vals[s] for s in t.key)] = fact
        view = FactView(fact, self)
        if t.is_output:
            self.step_outputs.append(view)
        return view

    def assert_input(self, tname: str, slots: dict) -> FactView:
        """Assert from outside the program: only `input` templates are allowed."""
        t = self.p.tmap.get(tname)
        if t is None or not t.is_input:
            raise PredRuntimeError(f"{tname} is not an input template; it cannot be asserted from outside")
        result = self.assert_fact(tname, slots)
        self._raise_errors()
        return result

    def view(self, fid: int) -> FactView:
        f = self._facts.get(fid)
        if f is None or not f.exists:
            raise Undefined(f"fact #{fid} no longer exists")
        return FactView(f, self)

    def facts(self, template: str | None = None) -> list[FactView]:
        if template is not None:            # walk only that template's facts, not all of memory
            if template not in self.p.tmap:
                return []
            t = self._templates.get(template)
            if t is None:
                t = self._templates[template] = self.env.find_template(template)
            return [FactView(f, self) for f in t.facts()]
        return [FactView(f, self) for f in self.env.facts() if f.template.name in self.p.tmap]

    def _mutation_target(self, view):
        """Validate ownership before interpreting an environment-local fact ID."""
        if (not isinstance(view, (FactView, FactRef)) or
                view._identity is not self._identity or view._engine is None or
                view._engine() is not self):
            raise PredRuntimeError("fact mutation requires a handle owned by this engine")
        f = self._facts.get(view.fact_id)
        if f is None or not f.exists:
            return None
        if isinstance(view, FactView) and view.template != f.template.name:
            raise PredRuntimeError("fact handle template does not match its live target")
        return f

    def retract(self, view) -> None:
        self._check_mutation_reentry()
        f = self._mutation_target(view)
        if f is not None:
            f.retract()
            self._facts.pop(view.fact_id, None)

    def _purge(self):
        """Drop Python references to facts CLIPS has retracted (e.g. by truth maintenance).
        clipspy fact objects pin retracted facts in CLIPS's garbage list; holding them all
        makes every later operation slower."""
        self._facts = {i: f for i, f in self._facts.items() if f.exists}
        self._keys = {k: f for k, f in self._keys.items() if f.exists}
        self._noloop = {i: r for i, r in self._noloop.items() if i in self._facts}

    # -------------------------------------------------------------- pending actions
    def _flush(self):
        pending, self._pending = self._pending, []
        for a, rule in pending:
            kind = a[0]
            try:
                if kind == "assert":
                    self.assert_fact(a[1], a[2], shadow=rule.shadow)
                elif kind == "retract":
                    self.retract(a[1])
                elif kind == "modify":
                    self._modify(a[1], a[2], origin=rule.idx)
                elif kind == "focus":
                    mods = [m for m in a[1]]
                    for m in mods:
                        if m not in self.p.mmap:
                            raise PredRuntimeError(f"focus on unknown module {m}")
                    # spec: the last listed is on top
                    for m in mods:
                        _lib.Focus(self._defmodule(clips_module(m)))
                elif kind == "ask":
                    self._ask(a[1], a[2], a[3])
                elif kind == "halt":
                    self._halted = a[1] or "halt"
            except PredRuntimeError as e:
                self.errors.append(f"{rule.ref}: {e}")

    def _check_mutation_reentry(self):
        if self._modifying:
            raise PredRuntimeError("host mutation during native rematching is not supported")

    def _modify(self, view, slots, *, origin=None):
        self._check_mutation_reentry()
        f = self._mutation_target(view)
        if f is None:
            self.notices.append(f"modify of retracted fact #{view.fact_id} ignored")
            return
        t = self.p.tmap[f.template.name]
        bad = set(slots) - set(t.slots)
        if bad:
            raise PredRuntimeError(f"{t.name} has no slot(s) {', '.join(sorted(bad))}")
        current = FactView(f, self).slots
        changes = {k: freeze(v) for k, v in slots.items()}
        for k, value in changes.items():
            _check_type(t, k, value)
        encoded = {k: encode(value, self) for k, value in changes.items()}
        old_k = new_k = None
        if t.key:
            old_k = (t.name,) + tuple(current[s] for s in t.key)
            new_vals = {**current, **changes}
            new_k = (t.name,) + tuple(new_vals[s] for s in t.key)
            if new_k != old_k:
                other = self._keys.get(new_k)
                if other is not None and other.exists:
                    raise PredRuntimeError(f"key conflict on modify of {t.name}")
        previous = self._noloop.pop(view.fact_id, None)
        if origin is not None:
            self._noloop[view.fact_id] = origin
        self._modifying = True
        try:
            # CLIPS rematches synchronously, so the origin must already be visible.
            f.modify_slots(**encoded)
        except Exception:
            self._noloop.pop(view.fact_id, None)
            if previous is not None:
                self._noloop[view.fact_id] = previous
            raise
        finally:
            try:
                if t.key:
                    # Native failure may happen before or after a change. Index
                    # the actual surviving fact, never the proposed snapshot.
                    for key in (old_k, new_k):
                        if self._keys.get(key) is f:
                            self._keys.pop(key)
                    if f.exists:
                        actual = FactView(f, self).slots
                        self._keys[(t.name,) + tuple(actual[s] for s in t.key)] = f
            finally:
                self._modifying = False
        if t.is_output:
            self.step_outputs.append(FactView(f, self))

    def _ask(self, jname, about, state):
        for f in self.facts("JudgmentRequest") + self.facts("Judgment"):
            if f.slots["q"] == jname and f.slots["about"] == about:
                return
        self.assert_fact("JudgmentRequest", {"q": jname, "about": about, "state": state})

    # -------------------------------------------------------------- running
    # Focus changes go through the C API: env.eval parses its argument through CLIPS's
    # string router, which calls back into Python for every character read.
    def _defmodule(self, clips_name: str):
        cache = self.__dict__.setdefault("_modptrs", {})
        ptr = cache.get(clips_name)
        if ptr is None:
            ptr = cache[clips_name] = _lib.FindDefmodule(self.env._env, clips_name.encode())
        return ptr

    def push_focus(self):
        mods = [m for m in self.p.focus if m in self.p.mmap]
        for m in reversed(mods):                 # the first listed ends up on top
            _lib.Focus(self._defmodule(clips_module(m)))
        self._stack = self._focus_stack()

    def _focus_stack(self) -> list[str]:
        return [str(m) for m in self.env.call("get-focus-stack")]

    def _restore_focus(self, before: list[str]):
        """CLIPS pops modules whose agendas are empty right after a firing, before our
        deferred actions (keep asserts, modify, …) have been applied. Put them back; modules
        pushed during the firing (auto-focus) stay on top."""
        after = self._focus_stack()
        k = 0
        while k < min(len(before), len(after)) and before[-1 - k] == after[-1 - k]:
            k += 1
        pushed = after[:len(after) - k]
        restore = pushed + before
        if restore != after:
            _lib.ClearFocusStack(self.env._env)
            for m in reversed(restore):
                _lib.Focus(self._defmodule(m))
        self._stack = list(restore)

    def _module_name(self, ptr) -> str:
        cache = self.__dict__.setdefault("_modnames", {})
        name = cache.get(ptr)
        if name is None:
            name = cache[ptr] = _ffi.string(_lib.DefmoduleName(ptr)).decode()
        return name

    def _set_strategy(self, module_clips_name: str):
        name = module_clips_name[3:].replace("__", ".")
        m = self.p.mmap.get(name)
        strat = STRATEGY[m.strategy if m else "recency"]
        if strat != self._strategy:
            self.env.strategy = strat
            self._strategy = strat

    def _raise_errors(self):
        if self.errors:
            raise PredRuntimeError("; ".join(self.errors))

    def run(self, budget: int | None = None, *, push_focus: bool = True) -> RunResult:
        if self.failure:
            raise PredRuntimeError(f"engine is faulted: {self.failure}")
        self._raise_errors()  # matching can fail during host assertions, before run()
        if push_focus:
            self.push_focus()
        budget = self.p.budget if budget is None else budget
        self.step_fired = []
        self.step_outputs = []
        self._halted = None
        fired, budget_hit, quiescent = 0, False, False
        env = self.env
        envp = env._env
        INTERN.running += 1
        try:
            while True:
                self._raise_errors()
                if self._halted:
                    break
                top = _lib.GetFocus(envp)
                if top == _ffi.NULL:
                    if self._process_judgments():
                        self.push_focus()
                        continue
                    quiescent = True
                    break
                _lib.SetCurrentModule(envp, top)
                if _lib.GetNextActivation(envp, _ffi.NULL) == _ffi.NULL:
                    _lib.PopFocus(envp)
                    if self._stack:
                        self._stack.pop(0)
                    continue
                if fired >= budget:
                    budget_hit = True
                    break
                name = self._module_name(top)
                if not self._stack or self._stack[0] != name:   # auto-focus or a focus action
                    self._stack = self._focus_stack()
                self._set_strategy(name)
                step = env.run(1)
                fired += step
                self._cleanup_firings += step
                if self._cleanup_firings >= self.CLEANUP_INTERVAL:
                    self._purge()
                    self._cleanup_firings = 0
                if _lib.GetFocus(envp) != top:      # CLIPS popped empty modules after the firing
                    self._restore_focus(self._stack)
                self._flush()
                if self.errors:
                    raise PredRuntimeError("; ".join(self.errors))
                INTERN.maybe_sweep()                # between firings: every encoded value is in a fact
        finally:
            INTERN.running -= 1
        _lib.SetCurrentModule(envp, self._defmodule("MAIN"))
        self._raise_errors()
        return RunResult(list(self.step_fired), quiescent, self._halted, budget_hit)

    def _process_judgments(self) -> bool:
        if self.judge_backend is None:
            return False
        reqs = self.facts("JudgmentRequest")
        for r in reqs:
            j = self.p.judgments.get(r.slots["q"])
            try:
                result = self.judge_backend(j, r.slots["about"], r.slots["state"]) if j else None
            except Exception as exc:
                raise PredRuntimeError(f"judgment {r.q}: {type(exc).__name__}: {exc}") from exc
            if result is None:
                answer, conf, status = None, 0.0, "abstain"
            else:
                answer, conf = result
                status = "answered"
            self.retract(r)
            self.assert_fact("Judgment", {"q": r.slots["q"], "about": r.slots["about"],
                                          "answer": answer, "conf": float(conf), "status": status})
        return bool(reqs)

    def decisions(self) -> list[FactView]:
        return sorted((f for t in DECISIONS for f in self.facts(t)), key=lambda f: f.fact_id)   # assertion order

    def hook(self, name: str, facts: list[tuple[str, dict]], *, privileged: bool = False,
             budget: int | None = None) -> HookResult:
        if self.failure:
            raise PredRuntimeError(f"engine is faulted: {self.failure}")
        before = {f.fact_id for name in self._event_templates for f in self.facts(name)}
        try:
            for t, slots in facts:
                (self.assert_fact if privileged else self.assert_input)(t, slots)
            res = self.run(budget)
            if self.errors:
                raise PredRuntimeError("; ".join(self.errors))
            decisions = self.decisions()
            verdict = "escalate" if (res.budget_hit or res.halted) else combine(decisions)
            outputs = list(self.step_outputs)
            return HookResult(verdict, [d for d in decisions if d.template not in ("Advice", "Note")],
                              outputs, [d for d in decisions if d.template in ("Advice", "Note")], res)
        except Exception as exc:
            # A firing may already have committed state. Preserve it for inspection;
            # never pretend that clearing errors rolls those mutations back.
            self.failure = f"{type(exc).__name__}: {exc}"
            self._pending.clear()
            if isinstance(exc, PredRuntimeError):
                raise
            raise PredRuntimeError(f"hook {name} failed: {self.failure}") from exc
        finally:
            # Include events from partially completed input assertion sequences.
            for template in self._event_templates:
                for event in self.facts(template):
                    if event.fact_id not in before:
                        self.retract(event)
            if self.errors and not self.failure:
                self.failure = "; ".join(self.errors)
                self._pending.clear()
                raise PredRuntimeError(self.failure)



def load_extern(root: str, dotted: str):
    """Import an extern python module. Modules inside the project are loaded by file path
    under a project-unique name, so several projects with an `ext` package can coexist
    in one process; anything else is imported normally."""
    import hashlib
    import importlib
    import importlib.util
    import sys

    rel = dotted.replace(".", os.sep)
    for cand in (os.path.join(root, rel + ".py"), os.path.join(root, rel, "__init__.py")):
        if os.path.exists(cand):
            name = f"_predext_{hashlib.md5(root.encode()).hexdigest()[:8]}_{dotted.replace('.', '_')}"
            mod = sys.modules.get(name)
            if mod is None:
                spec = importlib.util.spec_from_file_location(name, cand)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
            return mod
    return importlib.import_module(dotted)
