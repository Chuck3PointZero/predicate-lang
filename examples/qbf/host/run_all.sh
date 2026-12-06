#!/bin/bash
# The full benchmark: every set, every configuration, 600 s and 4 GB per run.
# Resumable: qbf_bench.py skips (instance, configuration) pairs already in the results.
cd "$(dirname "$0")"
C=solo,full,pa,pa+clauses,pa+cubes,pa+hints,solo-trusted
for set in small scaling structured; do
  python3 qbf_bench.py ../results/$set.jsonl --set $set --configs $C --timeout 600 --mem-gb 4 --jobs 3 >> ../results/$set.log 2>&1
done
echo ALL-DONE >> ../results/run_all.done
