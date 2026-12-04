#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
base='webarenaimages/postmill-populated-exposed-withimg@sha256:e5b9d29b26ca911048fb14a8d4806a871b796db85c2991d514a13df2af0e427f'
if [ "$#" -eq 1 ]; then
  echo 'c19eaed0886a008fe51370b36b22f61ed49f6392  '"$1" | sha1sum -c -
  docker load --input "$1"
  base=postmill-populated-exposed-withimg:latest
else
  docker buildx imagetools inspect --raw "$base" | python3 -c \
    'import json,sys; assert json.load(sys.stdin)["config"]["digest"] == "sha256:bd8ae768c200fc4d005672af33fe03d49c9a058ae33997f3d50576e84cf51a1d", "Unexpected forum image config"'
  docker pull "$base"
fi
# Containerd reports a manifest ID here, not the image config digest.
# The registry manifest or the complete upstream tar has already been verified.
docker image inspect "$base" >/dev/null
docker build --build-arg "FORUM_BASE=$base" -t rtc-reddit:0.1 -f docker/reddit/Dockerfile .
