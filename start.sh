#!/bin/sh
# Start HydraDB (private, 127.0.0.1 only), then either build the graph (MODE=build) or serve the app on $PORT.
# The HydraDB token is random per boot, readable only inside the container, and never printed.
set -eu
BASE=/var/lib/labelproof
mkdir -p "$BASE/store" "$BASE/cache" "$BASE/secrets"
umask 077
head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' >"$BASE/secrets/auth-token"
umask 022
export CLOUD_PROVIDER=local LOCAL_PATH="$BASE/store"
export GRAPH_NAMESPACE=default GRAPH_ID=default GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0
export GRAPH_BOLT_ADDR=127.0.0.1:7687 GRAPH_HTTP_ADDR=127.0.0.1:8443 GRAPH_ADMIN_ADDR=127.0.0.1:9090
export GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687
export GRAPH_DATA_CACHE_DIR="$BASE/cache" GRAPH_AUTH_TOKEN_FILE="$BASE/secrets/auth-token" GRAPH_ALLOW_PLAINTEXT=true
export GRAPH_SLATE_DB_CACHE_BYTES="${GRAPH_SLATE_DB_CACHE_BYTES:-100663296}"
export GRAPH_MAX_GRAPHBLAS_BYTES="${GRAPH_MAX_GRAPHBLAS_BYTES:-33554432}"
export GRAPH_DATA_CACHE_BYTES="${GRAPH_DATA_CACHE_BYTES:-268435456}"
export GRAPHBLAS_NTHREADS=1 OMP_NUM_THREADS=1 TOKIO_WORKER_THREADS=2 MALLOC_ARENA_MAX=2
export RUST_LOG="${RUST_LOG:-error}" GRAPH_LOG_LEVEL="${GRAPH_LOG_LEVEL:-error}"
export GRAPH_USAGE_REPORT_ENABLED=false RUST_MIN_STACK=33554432 HOME="$BASE"
cd "$BASE"
/usr/local/bin/graph-node &
HYDRA_PID=$!
i=0
until curl -sf -m 3 -o /dev/null http://127.0.0.1:9090/readyz; do
  i=$((i + 1)); [ "$i" -ge 180 ] && { echo "[boot] HydraDB not ready after 180s"; exit 1; }
  kill -0 "$HYDRA_PID" 2>/dev/null || { echo "[boot] HydraDB exited"; exit 1; }
  sleep 1
done
echo "[boot] HydraDB ready after ${i}s"
export HYDRA_URI=bolt://127.0.0.1:7687 HYDRA_TOKEN_FILE="$BASE/secrets/auth-token"
cd /app
if [ "${MODE:-serve}" = "build" ]; then
  /venv/bin/python scripts/build_graph.py && /venv/bin/python scripts/build_interactions.py
  kill -TERM "$HYDRA_PID"; wait "$HYDRA_PID" || true
  echo "[build] graph stored in $BASE/store"; exit 0
fi
/venv/bin/uvicorn app:app --host 0.0.0.0 --port "${PORT:-10000}" --workers 1 &
APP_PID=$!
while kill -0 "$HYDRA_PID" 2>/dev/null && kill -0 "$APP_PID" 2>/dev/null; do sleep 5; done
echo "[boot] a process exited; stopping"
kill "$HYDRA_PID" "$APP_PID" 2>/dev/null || true
exit 1
