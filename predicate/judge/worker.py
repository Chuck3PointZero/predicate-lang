# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The judgment worker: answers `JudgmentRequest`s for the engine (spec §10.3, §13.3).

For each request the engine hands it, the worker

  1. builds the state, if the judgment declares `collect` (host-side Python, run here and never in
     a match: it may do I/O);
  2. asks the judgment's backend, with a deadline, under `permute` option orders when the judgment
     asks for them, and abstains if the orders disagree;
  3. turns the distribution it gets back into a confidence itself: the probability of the likeliest
     option, after the optional temperature scaling in the calibration file;
  4. returns `(answer, confidence)`, or `None`, which the engine records as an abstention.

The *threshold* is applied by the engine's `judged` (spec §10.3: rules never see it), read from the
calibration file the judgment names. A timeout, a backend error, a malformed distribution, a missing
`collect` result or a disagreement between orders is an abstention, never an exception: a worker
that raised would fault the engine (spec §10.3).

The calibration file is JSON: `{"threshold": 0.8, "temperature": 1.5, "criteria": {...}}`. Only
`threshold` is required (the engine reads it). `temperature` (default 1) rescales the backend's
probabilities, `p ** (1 / T)` renormalised, which is how an over-confident model is brought into
line (Laya's model card recommends it); `criteria` describes the options to backends that want a
description of each.

Everything the worker did is in `journal` (and, with `journal_path`, appended to a JSONL file): the
inputs a replay needs (§13.4) and the outputs, one line per request.
"""
import concurrent.futures
import json
import math
import os
import time

from ..runtime.engine import load_extern
from .backends import JudgeError


def load_calibration(root, judgment):
    """The calibration file's contents ({} when the judgment names none)."""
    if not judgment.calibration:
        return {}
    with open(os.path.join(root, judgment.calibration), encoding="utf-8") as f:
        data = json.load(f)
    t = data.get("temperature", 1.0)
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or t <= 0:
        raise JudgeError(f"{judgment.calibration}: temperature must be a positive number, got {t!r}")
    crit = data.get("criteria", {})
    if not isinstance(crit, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in crit.items()):
        raise JudgeError(f"{judgment.calibration}: criteria must be an object of strings")
    return data


class Worker:
    """A callable `(judgment, about, state) -> (answer, conf) | None` for `Engine(judge_backend=...)`.

    backends     {backend name: Backend}; a judgment's `backend` selects one.
    timeout      seconds allowed for all the backend calls of one request (default 10).
    root         the project directory (calibration paths and `collect` modules are relative to it).
                 Defaults to the program's.
    journal_path append each request to this JSONL file.
    context      a callable returning extra fields for each journal entry (a session id, a turn).
    abstain_below_threshold
                 return an abstention instead of a low-confidence answer. Off by default, which is
                 the spec: a below-threshold `Judgment` is an answered fact that no `judged`
                 matches, and `abstained` fires only for a timeout or a backend error. Turn it on
                 when a program wants its `abstained` rules to cover "not sure enough" too.
    """

    def __init__(self, program, backends, *, timeout=10.0, root=None, journal_path=None, context=None,
                 abstain_below_threshold=False):
        self.abstain_below_threshold = abstain_below_threshold
        self.backends = dict(backends)
        self.timeout = timeout
        self.root = os.path.abspath(root or program.root)
        self.journal_path = journal_path
        self.context = context
        self.journal = []
        self._cal = {}
        self._collect = {}
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="judge")
        self._validate(program)

    def _validate(self, program):
        """Fail at construction, not mid-conversation: every judgment must be answerable."""
        for j in program.judgments.values():
            if j.backend not in self.backends:
                raise JudgeError(f"judgment {j.name}: no backend named {j.backend!r} "
                                 f"(configured: {sorted(self.backends) or 'none'})")
            self._cal[j.name] = load_calibration(self.root, j)
            if j.collect:
                self._collect[j.name] = self._load_collect(j)
            if j.permute and j.kind != "choice":
                raise JudgeError(f"judgment {j.name}: permute applies to `choice` judgments only")

    def _load_collect(self, j):
        mod, sep, fn = j.collect.partition(":")
        if not sep or not mod or not fn:
            raise JudgeError(f"judgment {j.name}: collect must be 'module:function', got {j.collect!r}")
        try:
            func = getattr(load_extern(self.root, mod), fn)
        except Exception as exc:  # noqa: BLE001
            raise JudgeError(f"judgment {j.name}: cannot load collect {j.collect!r}: {exc!r}") from exc
        if not callable(func):
            raise JudgeError(f"judgment {j.name}: collect {j.collect!r} is not callable")
        return func

    # -- the engine's hook -----------------------------------------------------------------------------
    def __call__(self, judgment, about, state):
        start = time.monotonic()
        entry = {"ts": round(time.time(), 3), "judgment": judgment.name, "about": about,
                 "state": dict(state), "backend": judgment.backend}
        result = None
        try:
            result = self._answer(judgment, about, state, entry, start + self.timeout)
        except Exception as exc:  # noqa: BLE001 - a worker never raises into the engine
            entry["error"] = f"{type(exc).__name__}: {exc}"
        model = getattr(self.backends.get(judgment.backend), "model", None)
        if model:
            entry["model"] = model
        entry["threshold"] = self._threshold(judgment)
        entry["answered"] = result is not None and (entry["threshold"] is None or result[1] >= entry["threshold"])
        if self.abstain_below_threshold and result is not None and not entry["answered"]:
            result = None
        entry["seconds"] = round(time.monotonic() - start, 3)
        if self.context:
            entry.update(self.context())
        self.journal.append(entry)
        if self.journal_path:
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        return result

    @staticmethod
    def _threshold(judgment):
        return judgment.threshold

    def _answer(self, judgment, about, state, entry, deadline):
        func = self._collect.get(judgment.name)
        if func is not None:
            state = func(about, dict(state))
            if not isinstance(state, dict):
                raise JudgeError(f"collect {judgment.collect!r} returned {type(state).__name__}, not a dict")
            entry["collected"] = state
        cal = self._cal[judgment.name]
        described = cal.get("criteria", {})
        backend = self.backends[judgment.backend]
        orders = self._orders(judgment)
        dists = [self._ask(backend, judgment, state, {o: described.get(o, o) for o in order}, deadline)
                 for order in orders]
        winners = {max(d, key=lambda k: (d[k], k)) for d in dists}
        if len(winners) > 1:
            entry["disagreement"] = sorted(winners)
            return None
        dist = self._temper({o: sum(d[o] for d in dists) / len(dists) for o in judgment.options},
                            cal.get("temperature", 1.0))
        top = max(judgment.options, key=lambda o: (dist[o], -judgment.options.index(o)))
        entry.update(answer=top, conf=round(dist[top], 6), distribution={o: round(p, 6) for o, p in dist.items()})
        return top, dist[top]

    @staticmethod
    def _orders(judgment):
        """The option orders to ask under: as declared, or `permute` rotations of it."""
        opts = list(judgment.options)
        n = min(max(int(judgment.permute or 1), 1), len(opts))
        return [opts[i:] + opts[:i] for i in range(n)]

    def _ask(self, backend, judgment, state, criteria, deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise JudgeError("timed out")
        future = self._pool.submit(backend.ask, judgment, state, criteria)
        try:
            raw = future.result(timeout=left)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise JudgeError("timed out") from exc
        return self._distribution(judgment, raw)

    @staticmethod
    def _distribution(judgment, raw):
        """A validated, normalised {option: p} over exactly the judgment's options."""
        if not isinstance(raw, dict) or set(raw) != set(judgment.options):
            raise JudgeError(f"backend answered options {sorted(raw) if isinstance(raw, dict) else raw!r}, "
                             f"not {sorted(judgment.options)}")
        total = 0.0
        for k, p in raw.items():
            if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or p < 0:
                raise JudgeError(f"backend gave a bad probability for {k!r}: {p!r}")
            total += p
        if total <= 0:
            raise JudgeError("backend gave no probability mass")
        return {k: p / total for k, p in raw.items()}

    @staticmethod
    def _temper(dist, temperature):
        if temperature == 1.0:
            return dist
        scaled = {k: (p ** (1.0 / temperature) if p > 0 else 0.0) for k, p in dist.items()}
        total = sum(scaled.values())
        return {k: v / total for k, v in scaled.items()}

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
