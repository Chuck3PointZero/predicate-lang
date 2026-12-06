# QBF with cooperating `.pred` agents

Decides prenex-CNF QBF (QDIMACS) with a team of `.pred` agents that coordinate only
through a Linda space (the [Linda service](../../docs/linda.md), whose tuple space is a `.pred` program). Every
answer comes with a certificate that an independent checker replays: a Q-resolution
refutation for FALSE, a cube-resolution proof for TRUE.

- [`DESIGN.md`](DESIGN.md): the agents, their tuples, why the decomposition fits QBF,
  the game structure, expected overheads. Written before implementation.
- [`REPORT.md`](REPORT.md): results, comparison of configurations, analysis, soundness
  argument.

```
examples/qbf/
  agents/rules/   vocab.pred        talking to the space (Op / Reply / Event)
                  formula.pred      clauses, cubes, ∀/∃-reduction, resolution, step validity
                  load.pred         reading the instance out of the space
                  searcher.pred     QDLL game-tree search with clause and cube learning;
                                    one program for Solo, Prover and Adversary (personas)
                  checker.pred      replays every lemma's derivation, confirms or rejects
                  coordinator.pred  publishes the instance, turns a checked proof into the answer
  host/           qbf_run.py        deterministic scheduler: agents + space, one instance
                  qbf_bench.py      instances × configurations, time and memory limits
                  qbf_report.py     tables from the results
                  qbf_tools.py      independent oracles: QDIMACS, brute force, proof checker,
                                    generators
                  qbf_instances.py  writes instances/{small,scaling,structured}
  instances/      the benchmark instances (QDIMACS)
  results/        benchmark results (JSONL)
```

## Run

```sh
python examples/qbf/host/qbf_run.py examples/qbf/instances/small/sanity-EA-false.qdimacs --config full --brute
python examples/qbf/host/qbf_bench.py results.jsonl --set small --configs solo,full --timeout 600 --mem-gb 4
python examples/qbf/host/qbf_report.py results.jsonl
```

Configurations:

| config | agents | shared clauses | shared cubes | move hints |
|---|---|---|---|---|
| `solo` | one searcher, both sides strong (baseline) | n/a | n/a | n/a |
| `pa` | Prover + Adversary (portfolio) | no | no | no |
| `pa+clauses` | Prover + Adversary | yes | no | no |
| `pa+cubes` | Prover + Adversary | no | yes | no |
| `pa+hints` | Prover + Adversary | no | no | yes |
| `full` | Prover + Adversary | yes | yes | yes |
| `solo-trusted` | reference only: Solo using its own lemmas before they are checked (breaks the rules; measures the cost of checking) | | | |

Every configuration also runs the Checker and the Coordinator. Lemmas are usable, even by
their producer, only after the Checker's `ok`.

## Tests

`tests/test_qbf.py` covers:
- the oracles;
- every configuration on the sanity pair;
- random instances against brute force;
- a forged lemma being rejected and never used;
- the space refusing a tuple type from anyone but its owner;
- deterministic replay, run-to-run and per agent from its recorded inbound log;
- withdrawal of level-tagged move tuples.
