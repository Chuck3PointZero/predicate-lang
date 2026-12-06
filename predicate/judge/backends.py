# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Backends: how a question reaches a model. A backend returns a distribution and nothing else.

The worker, not the backend, turns the distribution into a confidence and applies the threshold
(spec §13.3: "never from a vendor-supplied confidence field"), so a backend never reports how sure
it is.
"""
import json
import os
import urllib.request


class JudgeError(Exception):
    """A backend or worker failure. Always an abstention, never a crash (spec §10.3)."""


class Backend:
    """`ask(judgment, state, criteria)`: {option: probability}.

    `judgment` is the engine's `Judgment` (name, kind, question, options). `state` is the typed
    state the rule gave to `ask`, or what `collect` built. `criteria` is {option: description}
    *in the order the options are to be presented* (the worker permutes it for `permute`).
    """

    def ask(self, judgment, state, criteria):
        raise NotImplementedError


class OffBackend(Backend):
    """No judge: every question is an abstention. For running a program that asks without a model."""

    def ask(self, judgment, state, criteria):
        raise JudgeError("no judge configured")


class LayaBackend(Backend):
    """Laya (github.com/NandhaKishorM/laya) through `laya-serve`: `POST /v1/systemone`.

        pip install "laya[serve]"
        LAYA_API_KEY=secret LAYA_HOST=127.0.0.1 laya-serve

    Laya wants a description of every option. The language's `judgment` declaration names the
    options only, so descriptions come from the judgment's calibration file (`"criteria"`, an
    object keyed by option); an option with none is described by its own name.

    A `choice` is a Laya `choice`, a `yesno` a `noul` (the probability of yes), and a `score[a..b]`
    a Laya `score` whose levels are the options in order. Anything Laya reports about its own
    confidence is ignored.
    """

    def __init__(self, url, api_key=None, timeout=30.0):
        self.url = url.rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("LAYA_API_KEY")
        self.timeout = timeout
        self.model = None       # the checkpoint that answered last, for the journal

    def question(self, judgment, criteria):
        if judgment.kind == "yesno":
            return {"type": "noul", "instructions": judgment.question}
        if judgment.kind == "choice":
            return {"type": "choice", "instructions": judgment.question, "criteria": dict(criteria)}
        if judgment.kind == "score":
            return {"type": "score", "instructions": judgment.question, "criteria": list(criteria.values())}
        raise JudgeError(f"judgment kind {judgment.kind!r} is not supported by the Laya backend")

    def ask(self, judgment, state, criteria):
        body = {"state": state, "questions": {"q": self.question(judgment, criteria)}}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(self.url + "/v1/systemone", data=json.dumps(body).encode(),
                                         headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                got = json.load(response)
            answer = got["answers"]["q"]
            self.model = (got.get("routing") or {}).get("repo") or got.get("model")
        except Exception as exc:  # noqa: BLE001 - every failure is the worker's abstention
            raise JudgeError(f"{type(exc).__name__}: {exc}") from exc
        try:
            if answer["type"] == "noul":
                p = float(answer["noul"])
                return {"yes": p, "no": 1.0 - p}
            if answer["type"] == "score":
                # Laya keys a score's probabilities "0".."k-1"; the options are the levels, in order
                names = list(criteria)
                return {names[int(k)]: float(v) for k, v in answer["probabilities"].items()}
            return {str(k): float(v) for k, v in answer["probabilities"].items()}
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            raise JudgeError(f"unexpected answer from Laya: {exc!r}") from exc
