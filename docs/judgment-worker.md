# The judgment worker

Spec §10 defines judgments (`judgment`, `ask`, `judged`, `abstained`) and §13.3 the host-side worker
that answers them. The compile-time and rule-matching halves live in the engine. The worker is
`predicate.judge`: a reference implementation that you can use as it is, or replace.

```python
from predicate.judge import Worker, LayaBackend
worker = Worker(program, {"laya": LayaBackend("http://127.0.0.1:8000")})
engine = Engine(program, judge_backend=worker)
```

```sh
python -m predicate run PROJECT --facts FILE --judge laya=http://127.0.0.1:8000 \
       [--judge-timeout 10] [--judge-journal judgments.jsonl]
```

`--judge BACKEND=URL` maps the program's `backend "BACKEND"` to a `laya-serve` at URL (the key is
read from `$LAYA_API_KEY`). It can be given more than once. Installing and starting Laya is in
[install](install.md).

## What the worker does for a request

The engine's hook is `judge_backend(judgment, about, state) -> (answer, conf) | None`, called when
the focus stack empties, once per pending `JudgmentRequest`. For each one the worker:

1. **builds the state**, if the judgment declares `collect python "module:function"`: calls
   `function(about, state) -> dict` (host-side, may do I/O; never run in a match);
2. **asks the backend** the judgment's `question` over its options, within `timeout` seconds in all.
   With `permute n` on a `choice`, it asks under `n` rotations of the option order and **abstains if
   the likeliest option differs between orders**; otherwise it averages the distributions;
3. **computes the confidence itself**: the probability of the likeliest option, after the optional
   temperature scaling below. A backend's own confidence fields are never read (§13.3);
4. returns `(answer, conf)`, or `None`, which the engine records as `status: abstain`.

The threshold is **not** applied by the worker: `judged j(about: x) == a` matches when `conf` meets the
threshold in the judgment's calibration file (§10.3), so rules never see it. A below-threshold answer
is therefore an answered fact that no `judged` matches, and `abstained` does not fire for it. If a
program wants its `abstained` rules to cover "not sure enough" too, construct the worker with
`abstain_below_threshold=True`.

A **timeout, a backend error, a malformed distribution (wrong options, a negative or non-finite
probability, no mass), a failing `collect`, or disagreement between `permute` orders is an
abstention**, not an exception: a worker that raised would fault the engine. A worker **refuses to
start** if a judgment names a backend it was not given, a `collect` it cannot import, a bad
calibration file, or `permute` on a non-`choice` judgment, so those fail at start-up and not mid-run.

## Calibration file

`calibration "cal/x.json"` names a JSON file, relative to the project:

```json
{"threshold": 0.8, "temperature": 2.0, "criteria": {"billing": "refunds and charges", "tech": "bugs"}}
```

| key | used by | meaning |
|---|---|---|
| `threshold` | the engine | required; `judged` matches when `conf >= threshold` |
| `temperature` | the worker | default 1. Probabilities become `p ** (1/T)`, renormalised. `T > 1` softens an over-confident model |
| `criteria` | a backend | `{option: description}`; Laya wants a description of every option, which the `judgment` declaration does not carry. An option with none is described by its name |

A threshold means something only for the model and data it was fitted on. Laya's model card says its
probabilities ship over-confident and should be refitted on your own data before they are trusted;
fit the threshold on labelled examples of your own questions, with separate splits for choosing the
threshold and for a final sealed measurement. There is no tool for it in the repository yet.

## Backends

A backend subclasses `Backend` and implements `ask(judgment, state, criteria) -> {option: probability}`
(`criteria` is `{option: description}` in the order to present them). It returns a distribution and
nothing else. `LayaBackend` talks to `laya-serve`'s `POST /v1/systemone`: a `choice` is a Laya `choice`,
a `yesno` a `noul`, a `score[a..b]` a Laya `score`. `OffBackend` abstains on everything.

## The journal

With `journal_path`, every request is appended to a JSONL file; `worker.journal` holds the same in
memory. Each line has the judgment, `about`, the state sent (and `collected` if `collect` ran), the
answer, `conf`, the full `distribution`, the `threshold`, whether it was `answered`, any `error` or
`disagreement`, the backend `model` and `seconds`. It is what a replay needs (§13.4), and what an
analysis of how a judgment has been answering (for example, which answers have been stable enough to
write down as rules) would read.

## Not covered

- **Batching** pending requests that share a state and backend (§13.3): the engine hands the worker
  one request at a time, so the worker does too.
- **Time-outs inside the engine**: a request the hook never returns for stalls the run; the worker's
  deadline is what bounds it.
- Only `laya-serve`'s wire protocol is implemented. Another model is another `Backend` subclass.
