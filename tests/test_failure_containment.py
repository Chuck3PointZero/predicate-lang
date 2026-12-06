# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import aiohttp
import pytest
from linda.server import Space, Spaces, load_space_program
from linda.wire import to_fields
from predicate.runtime.engine import PredRuntimeError
from test_linda import run, with_server


def call(space, client, rid, op, values):
    fields,args=to_fields(values)
    replies=[]
    for send,payload in space.submit(client,rid,op,fields=fields,args=args,send=replies.append): send(payload)
    return replies[-1]


def test_bad_eval_leaves_committed_tuples_and_claims_usable():
    async def body(url,space):
        async with aiohttp.ClientSession() as session:
            async def request(op,values):
                async with session.post(url+"/v1/"+op,json={"client":"alice","tuple":values}) as response:
                    assert response.status == 200
                    return await response.json()
            assert (await request("claim",["reserved"]))["status"] == "ok"
            assert (await request("out",["saved",7]))["status"] == "ok"
            bad=await request("eval",["bad",{"eval":"factorial","args":[2000]}])
            assert bad["status"].startswith("error")
            assert (await request("out",["normal",1]))["status"] == "ok"
            assert (await request("rd",["saved",7]))["tuple"] == ["saved",7]
            assert (await request("in",["normal",1]))["tuple"] == ["normal",1]
            assert len(space.engine.facts("Writer")) == 1
            assert not space.engine.errors
    run(with_server(body))


def test_websocket_bad_eval_does_not_close_connection():
    async def body(url,space):
        async with aiohttp.ClientSession() as session:
            ws=await session.ws_connect(url+"/v1/ws?client=a")
            await ws.send_json({"id":"bad","op":"eval","tuple":[{"eval":"factorial","args":[2000]}]})
            assert (await ws.receive_json())["status"].startswith("error")
            await ws.send_json({"id":"ok","op":"out","tuple":["ok",1]})
            assert (await ws.receive_json())["status"] == "ok"
            await ws.close()
    run(with_server(body))


def test_unexpected_fault_is_contained_and_explicit_recovery_preserves_claims(monkeypatch):
    spaces=Spaces(load_space_program())
    bad,good=spaces.get("bad"),spaces.get("good")
    assert call(bad,"alice","claim","claim",["reserved"])["status"] == "ok"
    assert call(bad,"alice","saved","out",["saved",7])["status"] == "ok"
    committed=[dict(f.slots) for f in bad.engine.facts("Tuple")]
    original=bad.engine._flush
    def fail_after_mutation():
        original()
        raise PredRuntimeError("injected after mutation")
    monkeypatch.setattr(bad.engine,"_flush",fail_after_mutation)
    assert call(bad,"alice","partial","out",["partial",1])["status"].startswith("error")
    assert bad.engine.failure
    assert not bad.engine.facts("Request")
    assert not bad.engine._pending
    assert call(bad,"alice","next","out",["blocked",1])["status"].startswith("error")
    assert ["saved",7] in bad.tuples()
    assert len(bad.engine.facts("Writer")) == 1
    assert call(good,"b","ok","out",["other",1])["status"] == "ok"
    assert bad.tick() == []
    bad.recover(committed)
    assert bad.tuples() == [["saved",7]]
    assert "belongs to alice" in call(bad,"bob","forbidden","out",["reserved",1])["status"]
    assert call(bad,"alice","after","out",["after",1])["status"] == "ok"


def test_failed_recovery_keeps_original_space(monkeypatch):
    space=Space(load_space_program())
    space.engine.failure="test fault"
    before=space.engine
    with pytest.raises(PredRuntimeError): space.recover([{"unknown":1}])
    assert space.engine is before
    assert space.engine.failure


def test_tick_failure_does_not_stop_another_spaces_expiry(monkeypatch):
    now=[1000]
    p=load_space_program()
    bad,good=Space(p,clock=lambda:now[0]),Space(p,clock=lambda:now[0])
    fields,args=to_fields(["topic"])
    for space in (bad,good):
        replies=[]
        for send,payload in space.submit("a","sub","event",fields=fields,args=args,lease=1000,send=replies.append): send(payload)
    def fail(*args,**kwargs): raise PredRuntimeError("tick failed")
    monkeypatch.setattr(bad.engine,"hook",fail)
    now[0]=3000
    assert bad.tick() == []
    assert bad.engine.failure
    assert good.tick() == []
    assert good.mailbox("a").items[0]["kind"] == "expired"


def test_faulted_empty_space_is_not_silently_pruned():
    spaces=Spaces(load_space_program(),idle_ttl=0)
    space=spaces.get("failed")
    space.engine.failure="operator must inspect"
    space.last_used=0
    spaces.prune()
    assert spaces.get("failed") is space
    space.engine.watch=True
    previous_limit=getattr(space.engine,"trace_limit",None)
    space.recover([])
    assert space.engine.watch
    if hasattr(space.engine,"trace_limit"):
        assert space.engine.trace_limit == previous_limit


def test_callback_error_during_event_cleanup_is_not_success(tmp_path):
    from predicate.compiler import build,load_program
    from predicate.runtime.engine import Engine
    (tmp_path/"predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path/"ext.py").write_text('def broken():\n    raise ValueError("cleanup failure")\n')
    (tmp_path/"m.pred").write_text("""module m
extern python "ext" { pred broken() }
template Event: event, input {}
template Ready: state, input {}
rule guard
when
 Ready()
 not Event()
 check broken()
then
 halt "not reached"
end
""")
    generated,_,project=build(str(tmp_path))
    engine=Engine(load_program(generated,project.root))
    with pytest.raises(PredRuntimeError,match="cleanup failure"):
        engine.hook("test",[("Event",{}),("Ready",{})])
    assert engine.failure
    assert not engine.facts("Event")


def test_hook_cleanup_does_not_scan_every_stored_tuple(monkeypatch):
    space=Space(load_space_program())
    original=space.engine.facts
    def template_facts(template=None):
        assert template is not None, "hook cleanup scanned all working memory"
        return original(template)
    monkeypatch.setattr(space.engine,"facts",template_facts)
    assert call(space,"a","ok","out",["saved",1])["status"] == "ok"
