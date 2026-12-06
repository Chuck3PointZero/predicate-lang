# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The implicit `std` module (spec §5.4), shared by the compiler and the runtime."""

# name -> (kind, flows, slots)
STD_TEMPLATES = {
    "Self": ("state", ["input"], ["agent", "roles"]),
    "Tick": ("event", ["input"], ["now"]),
    "Deny": ("state", ["output"], ["event", "rule", "why"]),
    "Warn": ("state", ["output"], ["event", "rule", "why"]),
    "Note": ("state", ["output"], ["event", "why"]),
    "RequireReview": ("state", ["output"], ["event", "role", "why"]),
    "Escalate": ("state", ["output"], ["event", "to", "why"]),
    "Advice": ("state", ["output"], ["about", "rule", "why"]),
    "Obligation": ("state", [], ["do", "subject", "because"]),
    "JudgmentRequest": ("state", [], ["q", "about", "state"]),
    "Judgment": ("state", ["input"], ["q", "about", "answer", "conf", "status"]),
}

DECISIONS = ("Deny", "Warn", "Note", "RequireReview", "Escalate", "Advice")

BANDS = {"sense": 200, "guard": 100, "obligation": 50, "procedure": 0, "advice": -50,
         "cleanup": -100}

STRATEGIES = ("recency", "means_ends", "specificity", "lex", "breadth")

DEFAULT_FOCUS = ["sense", "guard", "procedure", "judge", "decide"]
