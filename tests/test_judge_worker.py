# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The reference judgment worker (predicate.judge): collect, permute, timeouts, calibration, the
Laya backend, and `python -m predicate run --judge`. Every backend here is a fake: a function, or a
local HTTP server speaking laya-serve's wire format. Nothing needs a model."""
import asyncio
import json
import os
import subprocess
import sys
import textwrap
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from predicate.compiler import build, load_program  # noqa: E402
from predicate.judge import Backend, JudgeError, LayaBackend, Worker  # noqa: E402
from predicate.runtime.engine import Engine  # noqa: E402

PROJECT = '''
module t

template Thing: event, input { name: str }
template Verdict: state, output { name: str; text: str }

judgment mood: choice[good, bad, meh] {
  question    "How is it?"
  state       { text: str }
  backend     "fake"
  calibration "cal/mood.json"
  abstain     note
  may_block   false
  %s
}

rule ask_mood
  salience advice
when
  Thing(name: n)
then
  ask mood(about: n, state: {"text": n})
end

rule is_good
  salience advice
when
  Thing(name: n)
  judged mood(about: n) == good
then
  assert Verdict(name: n, text: "good") keep
end

rule not_sure
  salience advice
when
  Thing(name: n)
  abstained mood(about: n)
then
  assert Verdict(name: n, text: "abstained") keep
end
'''


def make_project(tmp_path, cal=None, extra="", collect=None):
    root = tmp_path / "proj"
    (root / "rules").mkdir(parents=True)
    (root / "cal").mkdir()
    (root / "predicate.toml").write_text('[project]\nname = "judged"\n')
    (root / "rules" / "t.pred").write_text(PROJECT % extra)
    (root / "cal" / "mood.json").write_text(json.dumps(cal if cal is not None else {"threshold": 0.7}))
    if collect:
        (root / "ext").mkdir()
        (root / "ext" / "__init__.py").write_text("")
        (root / "ext" / "collect.py").write_text(textwrap.dedent(collect))
    path, _diags, proj = build(str(root))
    return load_program(path, proj.root)


class Fake(Backend):
    """Answers from a function (state, order) -> dist; records what it was asked."""

    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def ask(self, judgment, state, criteria):
        self.calls.append((dict(state), list(criteria), dict(criteria)))
        return self.fn(state, list(criteria))


def verdicts(program, worker, name="x"):
    eng = Engine(program, judge_backend=worker)
    eng.assert_input("Thing", {"name": name})
    res = eng.run()
    assert res.quiescent
    return [f.slots["text"] for f in eng.facts("Verdict")], eng


def test_a_confident_answer_is_judged(tmp_path):
    program = make_project(tmp_path)
    worker = Worker(program, {"fake": Fake(lambda s, o: {"good": 0.9, "bad": 0.05, "meh": 0.05})})
    assert verdicts(program, worker)[0] == ["good"]
    [e] = worker.journal
    assert e["answer"] == "good" and e["conf"] == 0.9 and e["threshold"] == 0.7 and e["answered"] is True
    assert e["state"] == {"text": "x"} and e["judgment"] == "mood" and "error" not in e


def test_below_the_threshold_is_an_answer_no_judged_matches_unless_asked_to_abstain(tmp_path):
    program = make_project(tmp_path)
    low = Fake(lambda s, o: {"good": 0.5, "bad": 0.3, "meh": 0.2})
    assert verdicts(program, Worker(program, {"fake": low}))[0] == []             # the spec's reading
    worker = Worker(program, {"fake": low}, abstain_below_threshold=True)
    assert verdicts(program, worker)[0] == ["abstained"]                          # an application's choice
    assert worker.journal[0]["answered"] is False and worker.journal[0]["conf"] == 0.5


def test_every_backend_failure_is_an_abstention_never_a_crash(tmp_path):
    program = make_project(tmp_path)

    def boom(s, o):
        raise RuntimeError("model fell over")

    bad = [boom,
           lambda s, o: {"good": 1.0},                                   # wrong options
           lambda s, o: {"good": float("nan"), "bad": 0.5, "meh": 0.5},  # not a probability
           lambda s, o: {"good": -1, "bad": 0.5, "meh": 0.5},
           lambda s, o: {"good": 0, "bad": 0, "meh": 0},                 # no mass
           lambda s, o: "good"]
    for fn in bad:
        worker = Worker(program, {"fake": Fake(fn)})
        assert verdicts(program, worker)[0] == ["abstained"], fn
        assert "error" in worker.journal[0]


def test_a_slow_backend_times_out_into_an_abstention(tmp_path):
    program = make_project(tmp_path)

    def slow(s, o):
        time.sleep(1.0)
        return {"good": 1.0, "bad": 0.0, "meh": 0.0}

    worker = Worker(program, {"fake": Fake(slow)}, timeout=0.1)
    start = time.monotonic()
    assert verdicts(program, worker)[0] == ["abstained"]
    assert time.monotonic() - start < 0.9 and "timed out" in worker.journal[0]["error"]
    worker.close()


def test_temperature_in_the_calibration_file_corrects_an_overconfident_model(tmp_path):
    program = make_project(tmp_path, cal={"threshold": 0.7, "temperature": 3.0})
    worker = Worker(program, {"fake": Fake(lambda s, o: {"good": 0.9, "bad": 0.05, "meh": 0.05})})
    assert verdicts(program, worker)[0] == []                       # 0.9 at T=3 is about 0.49: not sure enough
    assert 0.4 < worker.journal[0]["conf"] < 0.6


def test_collect_builds_the_state_in_the_worker_not_in_a_match(tmp_path):
    program = make_project(tmp_path, extra='collect     python "ext.collect:read_it"', collect='''
        def read_it(about, state):
            return {"text": "read by the worker: " + about + " / " + state["text"]}
    ''')
    fake = Fake(lambda s, o: {"good": 0.9, "bad": 0.05, "meh": 0.05})
    worker = Worker(program, {"fake": fake})
    verdicts(program, worker)
    assert fake.calls[0][0] == {"text": "read by the worker: x / x"}
    assert worker.journal[0]["collected"] == {"text": "read by the worker: x / x"}


def test_a_failing_collect_is_an_abstention(tmp_path):
    program = make_project(tmp_path, extra='collect     python "ext.collect:read_it"', collect='''
        def read_it(about, state):
            raise OSError("no such file")
    ''')
    worker = Worker(program, {"fake": Fake(lambda s, o: {"good": 1, "bad": 0, "meh": 0})})
    assert verdicts(program, worker)[0] == ["abstained"] and "no such file" in worker.journal[0]["error"]


def test_permute_asks_under_several_orders_and_abstains_on_disagreement(tmp_path):
    program = make_project(tmp_path, extra="permute     2")

    def position_biased(s, order):            # always says the first option it is shown
        return {o: (0.8 if i == 0 else 0.1) for i, o in enumerate(order)}

    fake = Fake(position_biased)
    worker = Worker(program, {"fake": fake})
    assert verdicts(program, worker)[0] == ["abstained"]
    assert [c[1] for c in fake.calls] == [["good", "bad", "meh"], ["bad", "meh", "good"]]
    assert worker.journal[0]["disagreement"] == ["bad", "good"]

    steady = Fake(lambda s, o: {"good": 0.9, "bad": 0.05, "meh": 0.05})
    worker = Worker(program, {"fake": steady})
    assert verdicts(program, worker)[0] == ["good"] and len(steady.calls) == 2


def test_a_worker_that_cannot_answer_a_judgment_refuses_to_start(tmp_path):
    program = make_project(tmp_path)
    with pytest.raises(JudgeError, match="no backend named 'fake'"):
        Worker(program, {"other": Fake(lambda s, o: {})})
    with pytest.raises(JudgeError, match="cannot load collect"):
        Worker(make_project(tmp_path / "a", extra='collect     python "ext.nowhere:fn"'), {"fake": Fake(None)})
    with pytest.raises(JudgeError, match="temperature"):
        Worker(make_project(tmp_path / "b", cal={"threshold": 0.5, "temperature": 0}), {"fake": Fake(None)})


def test_the_journal_is_a_jsonl_file(tmp_path):
    program = make_project(tmp_path)
    path = tmp_path / "j.jsonl"
    worker = Worker(program, {"fake": Fake(lambda s, o: {"good": 0.9, "bad": 0.05, "meh": 0.05})},
                    journal_path=str(path), context=lambda: {"session": "s1"})
    verdicts(program, worker)
    [line] = path.read_text().splitlines()
    assert json.loads(line)["session"] == "s1" and json.loads(line)["answer"] == "good"


# --- the Laya backend, against a server that speaks laya-serve's wire format -----------------------------
class Server:
    def __init__(self, handler):
        from aiohttp import web
        self.requests = []
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        async def route(request):
            body = await request.json()
            self.requests.append((request.headers.get("Authorization"), body))
            return web.json_response(handler(body))

        async def start():
            app = web.Application()
            app.add_routes([web.post("/v1/systemone", route)])
            self.runner = web.AppRunner(app)
            await self.runner.setup()
            await web.TCPSite(self.runner, "127.0.0.1", 0).start()
            self.url = f"http://127.0.0.1:{self.runner.addresses[0][1]}"
            ready.set()

        self.thread = threading.Thread(target=lambda: (asyncio.set_event_loop(self.loop),
                                                       self.loop.run_until_complete(start()),
                                                       self.loop.run_forever()), daemon=True)
        self.thread.start()
        ready.wait(10)

    def stop(self):
        asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)


@pytest.fixture()
def laya_server():
    servers = []

    def make(handler):
        servers.append(Server(handler))
        return servers[-1]

    yield make
    for s in servers:
        s.stop()


def laya_choice(body):
    q = next(iter(body["questions"].values()))
    names = list(q["criteria"])
    probs = {n: (0.8 if n == "good" else 0.1) for n in names}
    return {"model": "laya-rl-agent", "answers": {"q": {"type": "choice", "choice": "good", "probabilities": probs,
                                                         "confidence": 0.01, "answer_confidence": 0.99}}}


def test_the_laya_backend_sends_the_documented_request_and_takes_only_the_distribution(tmp_path, laya_server):
    server = laya_server(laya_choice)
    program = make_project(tmp_path, cal={"threshold": 0.7, "criteria": {"good": "things going well", "bad": "problems"}})
    worker = Worker(program, {"fake": LayaBackend(server.url, api_key="k")})
    assert verdicts(program, worker)[0] == ["good"]
    [(auth, body)] = server.requests
    assert auth == "Bearer k" and body["state"] == {"text": "x"}
    q = body["questions"]["q"]
    assert q["type"] == "choice" and q["instructions"] == "How is it?"
    assert q["criteria"] == {"good": "things going well", "bad": "problems", "meh": "meh"}   # from the cal file
    assert worker.journal[0]["conf"] == 0.8      # 0.8 / (0.8 + 0.1 + 0.1); Laya's own 0.99 is not used


def test_laya_noul_and_score_map_onto_yesno_and_score(laya_server):
    class J:
        def __init__(self, kind, options):
            self.name, self.kind, self.options, self.question = "j", kind, options, "Q?"

    server = laya_server(lambda body: {"answers": {"q": ({"type": "noul", "noul": 0.75}
                                                         if body["questions"]["q"]["type"] == "noul" else
                                                         {"type": "score", "score": 1.2,
                                                          "probabilities": {"0": 0.2, "1": 0.5, "2": 0.3}})}})
    backend = LayaBackend(server.url)
    assert backend.ask(J("yesno", ["yes", "no"]), {"a": 1}, {"yes": "yes", "no": "no"}) == {"yes": 0.75, "no": 0.25}
    got = backend.ask(J("score", ["1", "2", "3"]), {"a": 1}, {"1": "low", "2": "mid", "3": "high"})
    assert got == {"1": 0.2, "2": 0.5, "3": 0.3}
    assert server.requests[1][1]["questions"]["q"]["criteria"] == ["low", "mid", "high"]


def test_laya_failures_are_judge_errors(laya_server):
    class J:
        name, kind, options, question = "j", "choice", ["a"], "Q?"

    with pytest.raises(JudgeError):
        LayaBackend("http://127.0.0.1:9", timeout=0.5).ask(J, {}, {"a": "a"})
    server = laya_server(lambda body: {"unexpected": True})
    with pytest.raises(JudgeError):
        LayaBackend(server.url).ask(J, {}, {"a": "a"})


# --- the command line ----------------------------------------------------------------------------------
def test_run_answers_judgments_from_a_laya_server(tmp_path, laya_server):
    server = laya_server(laya_choice)
    make_project(tmp_path, cal={"threshold": 0.7})
    proj = str(tmp_path / "proj")
    facts = tmp_path / "facts.txt"
    facts.write_text('Thing(name: "x")\n')
    journal = tmp_path / "j.jsonl"
    cmd = [sys.executable, "-m", "predicate", "run", proj, "--facts", str(facts), "--judge", f"fake={server.url}",
           "--judge-journal", str(journal)]
    out = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, env={**os.environ, "LAYA_API_KEY": "k"})
    assert out.returncode == 0, out.stderr
    assert 'Verdict(name: "x", text: "good")' in out.stdout
    assert json.loads(journal.read_text())["answer"] == "good" and server.requests[0][0] == "Bearer k"
    # a backend name the program does not use is fine; one it needs but is not given is an error
    bad = subprocess.run(cmd[:-4] + ["--judge", f"other={server.url}"], capture_output=True, text=True, cwd=ROOT)
    assert bad.returncode == 1 and "no backend named 'fake'" in bad.stderr
    malformed = subprocess.run(cmd[:-4] + ["--judge", "nonsense"], capture_output=True, text=True, cwd=ROOT)
    assert malformed.returncode == 1 and "BACKEND=http" in malformed.stderr


def test_without_judge_the_request_stays_pending(tmp_path):
    make_project(tmp_path)
    facts = tmp_path / "facts.txt"
    facts.write_text('Thing(name: "x")\n')
    out = subprocess.run([sys.executable, "-m", "predicate", "run", str(tmp_path / "proj"), "--facts", str(facts)],
                         capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0 and "Verdict" not in out.stdout


# --- the agent_guard example's collect function ---------------------------------------------------------
def test_agent_guards_collect_reads_the_workspace_and_refuses_to_leave_it(tmp_path, monkeypatch):
    import importlib.util
    # loaded by path: several example projects have an `ext` package
    spec = importlib.util.spec_from_file_location("agent_guard_collect",
                                                  os.path.join(ROOT, "examples", "agent_guard", "ext", "collect.py"))
    collect = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collect)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    assert f() == 2\n")
    (tmp_path / ".test-output").mkdir()
    (tmp_path / ".test-output" / "test_a.txt").write_text("assert 3 == 2")
    monkeypatch.setenv("PREDICATE_WORKSPACE", str(tmp_path))
    assert collect.test_and_failure("tests/test_a.py::test_a", {}) == {
        "test_source": "def test_a():\n    assert f() == 2\n", "failure_output": "assert 3 == 2"}
    with pytest.raises(ValueError, match="outside the workspace"):
        collect.test_and_failure("../../etc/passwd::x", {})
