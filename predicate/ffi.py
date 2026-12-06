# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Markers for Python functions imported into .pred with `extern python` (spec §8.3).

They record intent only; the compiler checks signatures, and purity is the author's
responsibility (the reference runtime does not sandbox extern calls).
"""


def pure_fn(fn):
    fn.__pred_pure__ = "fn"
    return fn


def pure_pred(fn):
    fn.__pred_pure__ = "pred"
    return fn
