# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The Linda example end to end: a hosted .pred server, remote .pred clients, over REST
(HTTP and HTTPS) and WebSocket (WS and WSS)."""
import asyncio
import os
import shutil
import ssl
import subprocess
import sys

import aiohttp
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "examples", "linda", "host")
sys.path.insert(0, HOST)

import linda  # noqa: E402  (the service; the repository root is on sys.path)
import linda_client  # noqa: E402  (this example's client runner)


def run(coro, timeout=60):
    return asyncio.run(asyncio.wait_for(coro, timeout))


async def with_server(body, **kw):
    runner, url, spaces = await linda.start(**kw)
    try:
        return await body(url, spaces.get("default"))
    finally:
        await runner.cleanup()


def test_bag_of_tasks_over_mixed_transports():
    async def body(url, space):
        jobs = [linda_client.run_client(url, "ws", "worker", name="w1"),
                linda_client.run_client(url, "ws", "worker", name="w2"),
                linda_client.run_client(url, "rest", "worker", name="w3"),
                linda_client.run_client(url, "rest", "master", [("Job", {"tasks": 30, "workers": 3})],
                                        name="m")]
        results = await asyncio.gather(*jobs)
        return results, space.tuples(), space.waiting()

    results, left, waiting = run(with_server(body))
    *workers, master = results
    assert master == (f"sum of squares of 1..30 = {sum(i * i for i in range(1, 31))}", [])
    assert sum(int(w[0].split()[2]) for w in workers) == 30
    assert left == [] and waiting == []


def test_eval_is_computed_by_the_server():
    async def body(url, space):
        return await linda_client.run_client(url, "rest", "evaluator", [("Compute", {"n": 30})])
    assert run(with_server(body)) == ("fib(30) = 832040", [])


def test_rest_long_poll_times_out_and_is_reissued():
    async def body(url, space):
        worker = asyncio.create_task(linda_client.run_client(url, "rest", "worker", name="slow", poll=0.2))
        await asyncio.sleep(1.0)                   # several server-side timeouts happen here
        assert [w[0] for w in space.waiting()] == ["slow"]   # exactly one live wait, never a pile
        await linda_client.run_client(url, "ws", "master", [("Job", {"tasks": 2, "workers": 1})])
        return await worker
    assert run(with_server(body)) == ("worker finished 2 task(s)", [])


def test_a_dropped_websocket_withdraws_its_blocked_request():
    async def body(url, space):
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{linda_client.ws_url(url)}/v1/ws?client=gone")
            await ws.send_json({"id": "1", "op": "in", "pattern": ["never", {"?": "int"}]})
            await asyncio.sleep(0.2)
            before = space.waiting()
            await ws.close()
            await asyncio.sleep(0.2)
            return before, space.waiting()
    before, after = run(with_server(body))
    assert before == [("gone", "1", "in")] and after == []


def test_plain_json_rest_api():
    async def body(url, space):
        async with aiohttp.ClientSession() as s:
            async def call(op, **kw):
                async with s.post(f"{url}/v1/{op}", json=kw) as r:
                    return r.status, await r.json()
            out = [await call("out", tuple=["point", 3, 4.5, True]),
                   await call("rdp", pattern=["point", {"?": "int"}, {"?": "float"}, {"?": "bool"}]),
                   await call("inp", pattern=["point", {"?": "any"}, {"?": "any"}, {"?": "any"}]),
                   await call("inp", pattern=["point", {"?": "any"}, {"?": "any"}, {"?": "any"}]),
                   await call("eval", tuple=["cp", {"eval": "count_primes", "args": [100]}]),
                   await call("out", tuple=["bad", {"?": "int"}]),
                   await call("out", tuple=["bad", {"?": "widget"}]),
                   await call("in", pattern=["nothing"], timeout=0.2)]
            async with s.get(f"{url}/v1/tuples") as r:
                out.append(await r.json())
            return out
    o = run(with_server(body))
    assert o[0] == (200, {"id": o[0][1]["id"], "status": "ok", "tuple": []})
    assert o[1][1]["tuple"] == ["point", 3, 4.5, True]
    assert o[2][1]["status"] == "ok" and o[3][1]["status"] == "none"
    assert o[4][1]["tuple"] == ["cp", 25]
    assert o[5][1]["status"].startswith("error")
    assert o[6][0] == 400                           # rejected by the wire codec
    assert o[7][1]["status"] == "timeout"
    assert o[8] == {"tuples": [["cp", 25]], "waiting": [], "subscriptions": []}


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_https_and_wss_with_a_self_signed_certificate(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    ctx = ssl.create_default_context(cafile=str(cert))

    async def body(url, space):
        assert url.startswith("https://")
        jobs = [linda_client.run_client(url, "ws", "worker", name="tls-w", ssl_ctx=ctx),
                linda_client.run_client(url, "rest", "master", [("Job", {"tasks": 5, "workers": 1})],
                                        ssl_ctx=ctx)]
        return await asyncio.gather(*jobs)

    worker, master = run(with_server(body, cert=str(cert), key=str(key)))
    assert master == ("sum of squares of 1..5 = 55", [])
    assert worker == ("worker finished 5 task(s)", [])


def test_separate_client_processes():
    """Clients as real OS processes talking to a hosted server."""
    async def body(url, space):
        script = os.path.join(HOST, "linda_client.py")
        procs = [await asyncio.create_subprocess_exec(
                     sys.executable, script, "--server", url, "--transport", t, "--role", "worker",
                     "--name", f"p{i}", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                 for i, t in enumerate(["ws", "rest"])]
        procs.append(await asyncio.create_subprocess_exec(
            sys.executable, script, "--server", url, "--role", "master", "--tasks", "12",
            "--workers", "2", "--name", "pm", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT))
        outs = [(await p.communicate())[0].decode().strip() for p in procs]
        return outs, [p.returncode for p in procs]

    outs, codes = run(with_server(body), timeout=120)
    assert codes == [0, 0, 0], outs
    assert outs[2] == f"pm: sum of squares of 1..12 = {sum(i * i for i in range(1, 13))}"


# ---- v2: event (leased subscriptions) ---------------------------------------------

RESULTS = [("str", "result"), ("?int", ""), ("?int", "")]


async def subscribed(space, n=1):
    while len(space.subscriptions()) < n:
        await asyncio.sleep(0.01)


def watch(expect, lease=2000, renew=True, pattern=RESULTS):
    return [("Watch", {"pattern": pattern, "expect": expect, "lease": lease, "renew": renew})]


@pytest.mark.parametrize("transport", ["ws", "rest"])
def test_a_monitor_sees_every_result_even_though_the_master_takes_them(transport):
    async def body(url, space):
        mon = asyncio.create_task(linda_client.run_client(url, transport, "monitor", watch(20),
                                                          name="mon", poll=0.5))
        await subscribed(space)
        jobs = [linda_client.run_client(url, "ws", "worker", name="w1"),
                linda_client.run_client(url, "rest", "worker", name="w2"),
                linda_client.run_client(url, "ws", "master", [("Job", {"tasks": 20, "workers": 2})])]
        results = await asyncio.gather(*jobs)
        return results[-1], await mon, space.subscriptions(), space.tuples()

    master, monitor, subs, left = run(with_server(body))
    total = sum(i * i for i in range(1, 21))
    assert master == (f"sum of squares of 1..20 = {total}", [])
    assert monitor == (f"saw 20 match(es), total {total}", [])
    assert subs == [] and left == []                # unevent ended it; the master took every result


def test_an_unrenewed_lease_expires():
    async def body(url, space):
        res = await linda_client.run_client(url, "ws", "monitor", watch(5, lease=300, renew=False))
        return res, space.subscriptions()
    assert run(with_server(body)) == (("lease expired after 0 match(es)", []), [])


def test_renewal_keeps_a_subscription_alive():
    async def body(url, space):
        mon = asyncio.create_task(linda_client.run_client(url, "rest", "monitor", watch(1, lease=300),
                                                          name="m", poll=0.3))
        await subscribed(space)
        await asyncio.sleep(1.0)                    # three lease lengths
        alive = space.subscriptions()
        async with aiohttp.ClientSession() as s:
            await s.post(f"{url}/v1/out", json={"tuple": ["result", 1, 7]})
        return alive, await mon

    alive, monitor = run(with_server(body))
    assert len(alive) == 1 and alive[0][0].startswith("m/")
    assert monitor == ("saw 1 match(es), total 7", [])


def test_plain_json_event_api():
    async def body(url, space):
        async with aiohttp.ClientSession() as s:
            async def call(op, **kw):
                async with s.post(f"{url}/v1/{op}", json=kw) as r:
                    return await r.json()
            await call("out", tuple=["temp", "kitchen", 20])
            sub = await call("event", client="obs", rid="s1", lease=60000,
                             pattern=["temp", {"?": "str"}, {"?": "int"}])
            first = await call("events", client="obs", timeout=1)
            await call("out", tuple=["temp", "attic", 31])
            await call("out", tuple=["humidity", "attic", 50])
            second = await call("events", client="obs", timeout=1)
            empty = await call("events", client="obs", timeout=0.2)
            renew = await call("renew", client="obs", target="obs/s1", lease=1000)
            stranger = await call("unevent", client="eve", target="obs/s1")
            bad = await call("event", client="obs", pattern=["x"], lease=0)
            end = await call("unevent", client="obs", target="obs/s1")
            return sub, first, second, empty, renew, stranger, bad, end, space.subscriptions()

    sub, first, second, empty, renew, stranger, bad, end, subs = run(with_server(body))
    assert sub["status"] == "ok" and sub["tuple"][0] == "obs/s1" and isinstance(sub["tuple"][1], int)
    assert first["events"] == [{"event": "obs/s1", "kind": "match", "tuple": ["temp", "kitchen", 20], "seq": 1}]
    assert [e["tuple"] for e in second["events"]] == [["temp", "attic", 31]]
    assert empty["events"] == []
    assert renew["status"] == "ok" and renew["tuple"][0] > 0
    assert stranger["status"] == "none"
    assert bad["status"].startswith("error: a lease")
    assert end["status"] == "ok" and subs == []


def test_websocket_notifications_are_pushed_and_kept_while_disconnected():
    async def body(url, space):
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"{linda_client.ws_url(url)}/v1/ws?client=sub")
            await ws.send_json({"id": "1", "op": "event", "pattern": ["news", {"?": "str"}], "lease": 60000})
            reply = await ws.receive_json()
            await s.post(f"{url}/v1/out", json={"tuple": ["news", "one"]})
            pushed = await ws.receive_json()
            await ws.close()
            await s.post(f"{url}/v1/out", json={"tuple": ["news", "two"]})   # nobody listening
            ws = await s.ws_connect(f"{linda_client.ws_url(url)}/v1/ws?client=sub")
            later = await ws.receive_json()
            await ws.close()
            return reply, pushed, later

    reply, pushed, later = run(with_server(body))
    assert reply["id"] == "1" and reply["status"] == "ok" and reply["tuple"][0] == "sub/1"
    assert pushed["event"] == "sub/1" and pushed["tuple"] == ["news", "one"]
    assert later["event"] == "sub/1" and later["tuple"] == ["news", "two"]


# ---- spaces and keys -------------------------------------------------------------

from linda.keys import KeyTable, digest  # noqa: E402

KEYS = {"alice": "alice-secret", "bob": "bob-secret"}
TABLE = KeyTable([{"name": "alice", "sha256": digest(KEYS["alice"]), "spaces": ["alpha", "shared"]},
                  {"name": "bob", "sha256": digest(KEYS["bob"]), "spaces": ["shared"]}])


async def with_spaces(body, **kw):
    runner, url, spaces = await linda.start(**kw)
    try:
        return await body(url, spaces)
    finally:
        await runner.cleanup()


def test_spaces_do_not_see_each_other():
    async def body(url, spaces):
        async with aiohttp.ClientSession() as s:
            async def call(space, op, **kw):
                path = f"{url}/v1/s/{space}/{op}" if space else f"{url}/v1/{op}"
                async with s.post(path, json=kw) as r:
                    return await r.json()
            await call("a", "event", client="obs", rid="1", lease=60000, pattern=["k", {"?": "int"}])
            await call("b", "event", client="obs", rid="1", lease=60000, pattern=["k", {"?": "int"}])
            await call("a", "out", tuple=["k", 1])
            in_b = await call("b", "rdp", pattern=["k", {"?": "int"}])
            in_a = await call("a", "rdp", pattern=["k", {"?": "int"}])
            notes_a = await call("a", "events", client="obs", timeout=0.5)
            notes_b = await call("b", "events", client="obs", timeout=0.2)
            await call(None, "out", tuple=["d"])
            default = await call("default", "rdp", pattern=["d"])
            return in_a, in_b, notes_a, notes_b, default, sorted(spaces.by_name)

    in_a, in_b, notes_a, notes_b, default, names = run(with_spaces(body))
    assert in_a["tuple"] == ["k", 1] and in_b["status"] == "none"
    assert [n["tuple"] for n in notes_a["events"]] == [["k", 1]] and notes_b["events"] == []
    assert default["status"] == "ok"                # /v1/... is the space "default"
    assert names == ["a", "b", "default"]


def test_the_same_client_names_in_two_spaces_run_two_jobs():
    async def body(url, spaces):
        def job(space, tasks):
            return [linda_client.run_client(url, "ws", "worker", name="w", space=space),
                    linda_client.run_client(url, "rest", "master", [("Job", {"tasks": tasks, "workers": 1})],
                                            name="m", space=space)]
        results = await asyncio.gather(*job("one", 10), *job("two", 15))
        return results, [sp.tuples() for sp in spaces]

    results, left = run(with_spaces(body))
    assert results[1][0] == f"sum of squares of 1..10 = {sum(i * i for i in range(1, 11))}"
    assert results[3][0] == f"sum of squares of 1..15 = {sum(i * i for i in range(1, 16))}"
    assert results[0][0] == "worker finished 10 task(s)" and results[2][0] == "worker finished 15 task(s)"
    assert left == [[], []]


def test_keys_decide_who_may_use_a_space():
    async def body(url, spaces):
        async with aiohttp.ClientSession() as s:
            async def call(space, op, key=None, **kw):
                headers = {"Authorization": f"Bearer {KEYS[key]}"} if key else {}
                async with s.post(f"{url}/v1/s/{space}/{op}", json=kw, headers=headers) as r:
                    return r.status, await r.json()
            out = {
                "nokey": await call("shared", "out", tuple=["x"]),
                "badkey": (await s.post(f"{url}/v1/s/shared/out", json={"tuple": ["x"]},
                                        headers={"Authorization": "Bearer nope"})).status,
                "default": await call("default", "out", "alice", tuple=["x"]),
                "bob_alpha": await call("alpha", "out", "bob", tuple=["x"]),
                "alice_out": await call("shared", "out", "alice", tuple=["note", "hi"]),
                "bob_reads": await call("shared", "rdp", "bob", pattern=["note", {"?": "str"}]),
                "alice_sub": await call("shared", "event", "alice", client="obs", rid="s1", lease=60000,
                                        pattern=["note", {"?": "str"}]),
            }
            # bob, even calling his client "obs" too, cannot end alice's subscription
            out["bob_unevent"] = await call("shared", "unevent", "bob", client="obs", target="alice:obs/s1")
            out["alice_unevent"] = await call("shared", "unevent", "alice", client="obs", target="alice:obs/s1")
            async with s.get(f"{url}/v1/s/shared/tuples") as r:
                out["tuples_nokey"] = r.status
            return out

    o = run(with_spaces(body, keys=TABLE))
    assert o["nokey"][0] == 401 and o["nokey"][1]["status"].startswith("error: a valid API key")
    assert o["badkey"] == 401
    assert o["default"][0] == 403 and o["bob_alpha"][0] == 403
    assert o["alice_out"] == (200, {"id": o["alice_out"][1]["id"], "status": "ok", "tuple": []})
    assert o["bob_reads"][1]["tuple"] == ["note", "hi"]          # shared means shared
    assert o["alice_sub"][1]["tuple"][0] == "alice:obs/s1"       # client names are scoped by key
    assert o["bob_unevent"][1]["status"] == "none"
    assert o["alice_unevent"][1]["status"] == "ok"
    assert o["tuples_nokey"] == 401


def test_clients_with_keys_over_both_transports():
    async def body(url, spaces):
        async with aiohttp.ClientSession() as s:
            with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
                await s.ws_connect(f"{linda_client.ws_url(url)}/v1/s/alpha/ws?client=x")
            token = await s.ws_connect(
                f"{linda_client.ws_url(url)}/v1/s/alpha/ws?client=x",
                headers={"Authorization": f"Bearer {KEYS['alice']}"})
            await token.close()
        jobs = [linda_client.run_client(url, "ws", "worker", name="w", space="alpha", key=KEYS["alice"]),
                linda_client.run_client(url, "rest", "master", [("Job", {"tasks": 6, "workers": 1})],
                                        space="alpha", key=KEYS["alice"]),
                linda_client.run_client(url, "rest", "monitor", watch(1), space="alpha", key=KEYS["bob"])]
        return refused.value.status, await asyncio.gather(*jobs)

    status, (worker, master, monitor) = run(with_spaces(body, keys=TABLE))
    assert status == 401
    assert master == ("sum of squares of 1..6 = 91", [])
    assert monitor[0] == "could not subscribe: error: this key may not use space 'alpha'"
    assert monitor[1] == [("watch", "error: this key may not use space 'alpha'")]


def test_an_idle_empty_space_is_dropped_but_one_holding_tuples_is_kept():
    async def body(url, spaces):
        async with aiohttp.ClientSession() as s:
            await s.post(f"{url}/v1/s/empty/rdp", json={"pattern": ["x"]})
            await s.post(f"{url}/v1/s/full/out", json={"tuple": ["x"]})
        before = sorted(spaces.by_name)
        await asyncio.sleep(0.3)
        return before, sorted(spaces.by_name)
    assert run(with_spaces(body, idle_ttl=0.1)) == (["empty", "full"], ["full"])


def test_bad_space_names_are_refused():
    async def body(url, spaces):
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{url}/v1/s/{'x' * 65}/out", json={"tuple": ["x"]}) as r:
                return r.status
    assert run(with_spaces(body)) == 404


def test_key_table_tool(tmp_path):
    path = str(tmp_path / "keys.json")
    tool = [sys.executable, "-m", "linda", "keys"]
    key = subprocess.run(tool + ["new", "--file", path, "--name", "carol", "--space", "alpha", "--space", "beta"],
                         check=True, capture_output=True, text=True, cwd=ROOT).stdout.strip()
    assert key not in open(path).read()             # only the digest is stored
    grant = KeyTable.load(path).lookup(key)
    assert grant.name == "carol" and grant.spaces == {"alpha", "beta"}
    assert KeyTable.load(path).lookup("wrong") is None
    dup = subprocess.run(tool + ["new", "--file", path, "--name", "carol", "--space", "x"],
                         capture_output=True, text=True, cwd=ROOT)
    assert dup.returncode != 0
