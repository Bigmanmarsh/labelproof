# One container: the open-source HydraDB 0.5.0 engine + the LabelProof Python app.
# The label graph is built INTO the image at build time (CI or Render build), against real HydraDB,
# so the free instance boots in seconds instead of re-ingesting 860 label versions.
FROM ghcr.io/hydra-db/hydradb:0.5.0
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r requirements.txt
COPY labelproof ./labelproof
COPY scripts ./scripts
COPY public ./public
COPY splits ./splits
COPY app.py data_changed_labels.json ./
COPY snapshot ./snapshot
RUN /venv/bin/python scripts/fetch_data.py   # FDARxBench at the pinned commit, hash-checked
COPY --chmod=0755 start.sh /usr/local/bin/start.sh
ENV RUST_MIN_STACK=33554432 PYTHONUNBUFFERED=1 LP_ROOT=/app
# Build the graph inside HydraDB now (BUILD_GRAPH=1), then stop HydraDB cleanly; the store stays in the image.
ARG BUILD_GRAPH=1
RUN if [ "$BUILD_GRAPH" = "1" ]; then MODE=build /usr/local/bin/start.sh; fi
# Hugging Face Spaces (and some hosts) run the container as uid 1000, not root: let it write the store and caches.
RUN mkdir -p /var/lib/labelproof /app/bench/cache && chmod -R a+rwX /var/lib/labelproof /app
EXPOSE 10000
ENTRYPOINT ["/usr/local/bin/start.sh"]
