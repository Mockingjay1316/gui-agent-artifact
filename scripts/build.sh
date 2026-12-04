#!/usr/bin/env bash
# Build everything GUI Sentinel needs on an x86-64 Docker host.
#
#   scripts/build.sh            testbed images (skipped when present), the 316-case task suite,
#                               and the three gateway images
#   scripts/build.sh --rebuild  also rebuild the desktop, harness and logging images if present
#   scripts/build.sh --laya     also build the local Laya checker image (running it needs an NVIDIA GPU)
#
# The first run downloads the WebArena forum image: about 45 GB (53 GB unpacked).
set -euo pipefail
cd "$(dirname "$0")/.."
rebuild=0 laya=0
for arg in "$@"; do
  case "$arg" in
    --rebuild) rebuild=1 ;;
    --laya) laya=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done
[[ "$(uname -m)" == x86_64 ]] || { echo 'Run on an x86-64 host: the forum and desktop images are amd64-only.' >&2; exit 1; }
missing() { [[ $rebuild == 1 ]] || ! docker image inspect "$1" >/dev/null 2>&1; }

echo '== Testbed images'
docker image inspect rtc-reddit:0.1 >/dev/null 2>&1 || bash testbed/scripts/prepare_forum.sh
if missing rtc-desktop:0.1; then docker build -t rtc-desktop:0.1 -f testbed/docker/desktop/Dockerfile testbed; fi
if missing rtc-harness:0.1; then docker build -t rtc-harness:0.1 -f testbed/docker/harness/Dockerfile testbed; fi
if missing rtc-logging:0.1; then docker build -t rtc-logging:0.1 -f testbed/docker/logging/Dockerfile testbed; fi

echo '== Task suite: 301 attack cases and 15 benign controls'
suite=data/tasks/reddit-316
if [[ ! -f $suite/manifest.json ]]; then
  python3 scripts/prepare-task-suite.py --reference testbed/configs/reddit --output "$suite" --all-cases
fi
expected=$(sed -n "s/^SUITE_316_SHA256 = '\([0-9a-f]*\)'$/\1/p" scripts/run-matrix.py)
actual=$(sha256sum "$suite/manifest.json" | cut -d' ' -f1)
[[ "$actual" == "$expected" ]] || { echo "Task suite manifest $actual differs from the report's $expected" >&2; exit 1; }

echo '== Gateway images'
rm -rf .build && mkdir -p .build/reference .build/nlip data/runs
printf '%s\n' '**/__pycache__' '**/*.pyc' > .build/.dockerignore
cp testbed/pyproject.toml testbed/uv.lock .build/reference/
cp -R testbed/src .build/reference/
cp -R gui_sentinel prompts configs integration requirements-env.txt ETHICS.md LICENSE .build/nlip/
docker build --platform linux/amd64 -f Dockerfile.env -t gui-sentinel-nlip:0.1 .
docker build --platform linux/amd64 -f Dockerfile.harness -t gui-sentinel-harness:0.1 .
docker build --platform linux/amd64 -f Dockerfile.controller -t gui-sentinel-controller:0.1 .build

if [[ $laya == 1 ]]; then
  echo '== Laya checker image'
  docker build --platform linux/amd64 -t gui-sentinel-laya:0.5.3 integration/laya
fi
echo 'Done. Next: cp .env.example .env, set MODEL_KEY_FILE, then docker compose up -d'
