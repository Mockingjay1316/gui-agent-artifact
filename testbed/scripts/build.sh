#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Tasks are already exported to configs/reddit; re-import them only after fetch_sources.sh.
bash scripts/prepare_forum.sh "$@"
docker build -t rtc-desktop:0.1 -f docker/desktop/Dockerfile .
docker build -t rtc-harness:0.1 -f docker/harness/Dockerfile .
docker compose build
