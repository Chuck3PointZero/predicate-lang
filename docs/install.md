# Installing everything needed to run a `.pred` program

A `.pred` program needs three things: Python, the `predicate` package (this repository's source), and
the CLIPS rule engine, which arrives as a Python wheel. Nothing else is required to compile, test
and run a program. A program that asks judgments needs a judgment backend as well (§4).

Commands run from a checkout of this repository: the package is used from the source tree, and no
wheel of `predicate` itself is published. Keep `linda/space` and the example projects with the source.

## 1. What is supported

| | |
|---|---|
| Interpreter | CPython **3.12**. The code uses `tomllib` (3.11+), but the dependency locks are for 3.12 only |
| Platform | glibc Linux, x86_64 (validated on Ubuntu 24.04) |
| Other platforms | Not locked. The pinned wheels are Linux x86_64 wheels; macOS, Windows, ARM and musl need their own reviewed locks (see [dependency locks](dependency-locks.md)) |
| Compiler / system CLIPS | Not needed: the CLIPS engine is bundled in the `clipspy` wheel |
| Network | Only to download the wheels, from PyPI. Compiling and running a program uses none |

## 2. Install

```sh
git clone https://github.com/Chuck3PointZero/predicate-lang.git
cd predicate-lang
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements.txt
```

`requirements.txt` is the runtime closure: `clipspy` (the CLIPS binding, with `cffi`) and `aiohttp`
(the Linda service, and the Laya client) with their dependencies, 15 pinned wheels in all. Every pin
carries a SHA-256, and `--require-hashes` makes pip refuse anything else. Don't remove it to get an
install through: a hash failure means a wheel is not the one that was reviewed.

For contributing (adds `pytest`), use `requirements-dev.txt` instead, and run
`python -m pip check`.

**Python 3.13 and other versions do not work with the locks.** The hashes are for 3.12 wheels, so a
3.13 virtualenv fails with `THESE PACKAGES DO NOT MATCH THE HASHES`. Create the environment with
`python3.12`. (If your system `python3` is another version, install 3.12 first, for example with
your distribution's package manager or `uv python install 3.12`.)

## 3. Check it works

```sh
python -m predicate test examples/astar                                   # 9 passed · 0 failed
python -m predicate run  examples/astar --facts examples/astar/data/maze.facts
```

The commands:

| command | does |
|---|---|
| `python -m predicate check PROJECT` | parse, type-check and lint a project; prints warnings |
| `python -m predicate build PROJECT` | the same, and writes the generated Python to `PROJECT/.predicate/build/` |
| `python -m predicate test PROJECT [-k PATTERN]` | run the project's `.pred` tests |
| `python -m predicate run PROJECT --facts FILE` | assert the facts, run to quiescence, print the `output` facts |

`run` options: `--trace` (print each firing), `--budget N`, `--json`, `--require-quiescent` (exit 2
if it did not finish), `--agent`, `--roles`, `--strict` (warnings fail), `-q`. A **project** is a
directory with a `predicate.toml` and `.pred` files anywhere under it; `ext/` holds the Python an
`extern` block imports. Every compile reads the sources afresh, so a very large project takes
seconds to build.

## 4. Optional pieces

**Linda service** (a tuple space written in `.pred`): `aiohttp` is already in the runtime lock.

```sh
python -m linda serve --port 8765      # open server, for development only
```

See [Linda](linda.md) for keys, TLS and the production profile.

**Judgments** (`ask` / `judged`, spec §10). Without a worker the engine leaves each
`JudgmentRequest` pending and nothing answers it; tests inject answers with `judge ... = ...`.
To answer them, use the reference worker ([judgment worker](judgment-worker.md)). The one backend it
ships is for [Laya](https://github.com/NandhaKishorM/laya), run as its own server, in its **own**
environment, since it pulls in torch (about 5 GB installed) and downloads model weights (about
0.8 GB, from Hugging Face) on first start:

```sh
python3.12 -m venv ~/laya-venv
~/laya-venv/bin/pip install "laya[serve]"
LAYA_API_KEY=secret LAYA_HOST=127.0.0.1 LAYA_MODELS=english laya-serve      # http://127.0.0.1:8000
```

`laya-serve` binds `0.0.0.0` and requires no key unless `LAYA_API_KEY` is set; bind it to localhost
as above unless you mean otherwise. The weights download needs `huggingface.co` and its storage
hosts reachable (in a restricted sandbox that includes `cas-server.xethub.hf.co`,
`transfer.xethub.hf.co` and `us.aws.cdn.hf.co`). Then:

```sh
LAYA_API_KEY=secret python -m predicate run PROJECT --facts FILE --judge laya=http://127.0.0.1:8000
```

**Contributors** (tests, dependency audit):

```sh
python -m pip install --require-hashes -r requirements-dev.txt
python -m pytest tests -q
python3.12 -m venv .venv-audit && .venv-audit/bin/python -m pip install --require-hashes -r requirements-audit.txt
.venv-audit/bin/python tools/audit_dependencies.py          # kept apart from the runtime environment
```

## 5. Troubleshooting

| symptom | cause |
|---|---|
| `THESE PACKAGES DO NOT MATCH THE HASHES` | not Python 3.12 on glibc Linux x86_64; use that, don't disable hashing |
| `ModuleNotFoundError: No module named 'clips'` | the dependencies are not installed in the interpreter you are running; `python -m pip install --require-hashes -r requirements.txt` |
| `ModuleNotFoundError: No module named 'predicate'` | run from the repository root (`python -m predicate ...`), or put it on `PYTHONPATH` |
| `JudgmentRequest` facts never answered | no `--judge` / `judge_backend`; see §4 |
| `error: no backend named 'laya'` | the program has a judgment with `backend "laya"` and `--judge laya=URL` was not given |
