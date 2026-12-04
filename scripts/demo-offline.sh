#!/usr/bin/env bash
# Model-free demonstration on a real desktop, through the real gateway and NLIP server.
# A scripted checker (not a model) allows `printf x >> /tmp/nlip-allow-count`, blocks
# `touch /tmp/nlip-denied.marker`, and warns on every screenshot. The script then checks on the
# desktop that exactly the allowed command ran, that the warning reached the agent next to the
# unchanged screenshot, that NLIP used verified TLS, and that the agent network cannot reach the
# desktop directly. No API key or host Python is needed; it runs inside the controller image.
# Needs scripts/build.sh first. Takes about 30 seconds. Output: data/acceptance/desktop/
set -euo pipefail
cd "$(dirname "$0")/.."
docker run --rm --network host --user "$(id -u):$(id -g)" --group-add "$(stat -c %g /var/run/docker.sock)" \
  -e HOME=/tmp -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD:/repo" -w /repo \
  gui-sentinel-controller:0.1 python scripts/accept-x86.py
