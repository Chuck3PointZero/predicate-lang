# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The reference judgment worker (spec §10 and §13.3) and a backend for Laya.

A program asks a typed question with `ask`; the engine leaves a `JudgmentRequest`; the *worker*
answers it between cycles. This package is that worker. Wire it in with

    from predicate.judge import Worker, LayaBackend
    worker = Worker(program, {"laya": LayaBackend("http://127.0.0.1:8000")})
    engine = Engine(program, judge_backend=worker)

or from the command line, `python -m predicate run PROJECT --judge laya=http://127.0.0.1:8000`.
See docs/judgment-worker.md.
"""
from .backends import Backend, JudgeError, LayaBackend, OffBackend
from .worker import Worker, load_calibration

__all__ = ["Backend", "JudgeError", "LayaBackend", "OffBackend", "Worker", "load_calibration"]
