#!/bin/sh
# Local build: 4 Kuzu shards (Kuzu's file and buffer pool grow badly past ~600 label versions in one DB).
set -e
for s in 0 1 2 3; do ../.venv/Scripts/python scripts/build_graph.py --shard $s; done
../.venv/Scripts/python scripts/build_interactions.py
