# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import asyncio
import aiohttp
from linda.client import WsConnector
from linda.server import Space, load_space_program
from linda.wire import to_fields
from test_linda import run, with_server


def test_reconnect_can_subscribe_while_old_lease_survives():
    async def body(url, space):
        async with aiohttp.ClientSession() as session:
            first=await WsConnector.connect(url+"/v1","observer",session)
            a=await first.request({"op":"event","pattern":["topic",{"?":"int"}],"lease":60000})
            await first.close()
            second=await WsConnector.connect(url+"/v1","observer",session)
            try:
                b=await second.request({"op":"event","pattern":["topic",{"?":"int"}],"lease":50000})
                assert a["tuple"][0] != b["tuple"][0]
                assert len(space.subscriptions()) == 2
                queue=asyncio.Queue()
                second.listen(queue.put_nowait)
                async with session.post(url+"/v1/out",json={"tuple":["topic",7]}) as response:
                    assert (await response.json())["status"] == "ok"
                notes=[await asyncio.wait_for(queue.get(),2) for _ in range(2)]
                assert {p["event"] for p in notes} == {a["tuple"][0],b["tuple"][0]}
                assert not space.engine.errors
            finally:
                await second.close()
    run(with_server(body))


def test_duplicate_subscription_id_is_a_request_error_not_a_runtime_fault():
    space=Space(load_space_program(),clock=lambda:0)
    replies=[]
    fields,args=to_fields(["topic",{"?":"int"}])
    def submit(lease):
        for send,p in space.submit("observer","same","event",fields=fields,args=args,lease=lease,send=replies.append): send(p)
        return replies[-1]
    assert submit(60000)["status"] == "ok"
    assert submit(50000)["status"].startswith("error")
    assert len(space.subscriptions()) == 1
    assert not space.engine.errors
    for send,p in space.submit("observer","next","out",fields=(("str","topic"),("int","1")),send=replies.append): send(p)
    assert replies[-1]["status"] == "ok"


def test_duplicate_inflight_request_preserves_original_route():
    space=Space(load_space_program())
    replies=[]
    fields,args=to_fields(["later"])
    assert not space.submit("a","same","in",fields=fields,args=args,send=replies.append)
    duplicate=[]
    for send,p in space.submit("a","same","out",fields=fields,send=duplicate.append): send(p)
    assert duplicate[0]["status"].startswith("error")
    for send,p in space.submit("b","out","out",fields=fields): send(p)
    assert replies[0]["status"] == "ok"
