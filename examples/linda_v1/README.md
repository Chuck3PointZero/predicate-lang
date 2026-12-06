# Linda on `.pred` — v1 (frozen)

This is the saved v1: out, in, rd, inp, rdp, eval, cancel. It is kept unchanged; the
evolving version, with the `event` subscription, is `examples/linda/`. Git tag: `linda-v1`.

A Linda tuple space whose server and clients are both `.pred` programs. The Python
hosts only move messages: the server host connects the network to the space engine,
the client host connects a client engine to the network.

```
examples/linda/
  server/rules/   fields.pred    tuple fields and pattern matching
                  evalfns.pred   the functions `eval` may call (fib, factorial, …)
                  space.pred     the tuple space: out, in, rd, inp, rdp, eval, cancel
                  space.test.pred
  client/rules/   vocab.pred     Op / Reply: how a client program talks to its host
                  master.pred    bag of tasks: hand out tasks, add up results
                  worker.pred    take a task, out its result, repeat
                  evaluator.pred eval a tuple on the server, rd it back
  host/           linda_server.py  REST + WebSocket server (aiohttp), optional TLS
                  linda_client.py  runs a client program over REST or WebSocket
                  linda_wire.py    JSON <-> (kind, text) fields
```

## Run it

```sh
python examples/linda_v1/host/linda_server.py --port 8765          # add --cert/--key for HTTPS/WSS
python examples/linda_v1/host/linda_client.py --server http://127.0.0.1:8765 --transport ws   --role worker &
python examples/linda_v1/host/linda_client.py --server http://127.0.0.1:8765 --transport rest --role worker &
python examples/linda_v1/host/linda_client.py --server http://127.0.0.1:8765 --role master --tasks 20 --workers 2
python examples/linda_v1/host/linda_client.py --server http://127.0.0.1:8765 --role evaluator --n 30
```

## Operations

| Op | Meaning |
|---|---|
| `out(t)` | Store a tuple |
| `in(p)` | Take a matching tuple; block until one exists |
| `rd(p)` | Read a matching tuple without taking it; block until one exists |
| `inp(p)`, `rdp(p)` | Like `in` / `rd`, but answer `none` instead of blocking |
| `eval(t)` | The server computes the tuple's eval fields with `.pred` functions, then stores it like `out` |
| `cancel(rid)` | Withdraw one of your blocked requests (used for REST timeouts and dropped connections) |

Which matching tuple `in`/`rd` gets is unspecified, as in Linda. Blocked requests are
served fairly: blocked readers see a new tuple before a taker removes it, and the taker
that has waited longest gets it.

## Wire protocol

A tuple is a JSON array of values; a formal is `{"?": "int"}` (`int`, `str`, `float`,
`bool`, or `any`); an eval field is `{"eval": "fib", "args": [30]}`.

```sh
curl -s localhost:8765/v1/out  -d '{"tuple": ["point", 3, 4.5]}'
curl -s localhost:8765/v1/rd   -d '{"pattern": ["point", {"?": "int"}, {"?": "float"}]}'
curl -s localhost:8765/v1/eval -d '{"tuple": ["f", {"eval": "fib", "args": [40]}]}'
curl -s localhost:8765/v1/in   -d '{"pattern": ["job", {"?": "int"}], "timeout": 5}'
curl -s localhost:8765/v1/tuples
```

REST answers `{"id", "status", "tuple"}`; a blocking `in`/`rd` long-polls up to `timeout`
seconds (default 30), then answers `"timeout"` after withdrawing the request. Over
WebSocket (`/v1/ws?client=NAME`) each message is `{"id", "op", "tuple" | "pattern"}` and
answers are pushed when they happen; closing the socket withdraws its blocked requests.
