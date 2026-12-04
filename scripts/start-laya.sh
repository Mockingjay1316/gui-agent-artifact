#!/usr/bin/env bash
# Start the local Laya checker used by the laya-egress and laya-ingress presets.
# Needs an NVIDIA GPU and the NVIDIA Container Toolkit; build the image with scripts/build.sh --laya.
# The first start downloads the pinned Vega decision head and the Qwen3.5-0.8B reader from Hugging Face.
# The port is published only on the Docker bridge, where gateways reach it as host.docker.internal.
set -euo pipefail
gpu="${LAYA_GPU:-0}"
port="${LAYA_PORT:-45123}"
bridge=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
docker run -d --name gui-sentinel-laya --restart unless-stopped --gpus "device=$gpu" \
  -p "$bridge:$port:8000" -v gui-sentinel-laya-cache:/cache gui-sentinel-laya:0.5.3
echo "Laya is starting on $bridge:$port; gateways use LAYA_URL=http://host.docker.internal:$port/v1/systemone"
echo "Check it with: docker logs -f gui-sentinel-laya"
