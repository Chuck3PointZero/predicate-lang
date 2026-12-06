# A bag of tasks on the Linda service

An application of the [Linda service](../../docs/linda.md) in which the clients are `.pred`
programs too: a master hands out tasks, workers square them, an evaluator asks the server
to compute a tuple with `eval`, and monitors watch the results with `event`
subscriptions. The server is the service itself (`python -m linda serve`). This folder
holds only the clients.

```
examples/linda/
  client/rules/   vocab.pred      the client protocol: Op / Reply / Event / Done
                  master.pred     hand out tasks, add up results
                  worker.pred     take a task, out its result, repeat
                  evaluator.pred  eval a tuple on the server, rd it back
                  monitor.pred    subscribe with event, count matches, renew, unevent
  host/           linda_client.py runs one client role (linda.client.run_program)
                  linda_demo.py   a server and every role, in one command
```

## Run it

```sh
python examples/linda/host/linda_demo.py
```

It starts a server and runs, over both REST and WebSocket:
- the workers, master and evaluator;
- a monitor that must see the same total as the master;
- a monitor whose unrenewed lease must expire.

It exits non-zero if any answer is wrong.

Or by hand, against a running server:

```sh
python -m linda serve --port 8765 &
python examples/linda/host/linda_client.py --server http://127.0.0.1:8765 --transport ws   --role worker &
python examples/linda/host/linda_client.py --server http://127.0.0.1:8765 --transport rest --role worker &
python examples/linda/host/linda_client.py --server http://127.0.0.1:8765 --role master --tasks 20 --workers 2
python examples/linda/host/linda_client.py --server http://127.0.0.1:8765 --role evaluator --n 30
python examples/linda/host/linda_client.py --server http://127.0.0.1:8765 --role monitor \
       --watch '["result", {"?": "int"}, {"?": "int"}]' --expect 20 --lease 2000
```

With a keyed server, pass `--space alpha` and the key in `$LINDA_KEY`.

## How the clients work

Each role is a set of rules in one `.pred` program, selected by a `Role` fact. A rule asks
the space for something by asserting an `Op`, and reacts to the `Reply`. For example, the
master's first rule outs one `("task", i, i + 1)` per job and asks for as many results:

```pred
rule hand_out
when
  Role(name: "master")
  Job(tasks: n)
  not Collected()
then
  assert Collected(count: 0, total: 0) keep
  for i in range(n) {
    assert Op(tag: "task-" + str(i), op: "out", fields: [str_f("task"), int_f(i), int_f(i + 1)]) keep
  }
  for i in range(n) {
    assert Op(tag: "collect-" + str(i), op: "in", fields: [str_f("result"), any_int(), any_int()]) keep
  }
end
```

Workers stop on a task with index −1, which the master outs once it has every result.
The protocol is described in [`docs/linda.md` §7](../../docs/linda.md#7-writing-a-client-in-pred).
