#!/usr/bin/env bash
# Optional: clone the pinned upstream sources into vendor/ (ignored by Git).
# Only needed to re-import tasks (scripts/import_tasks.py) or run tests/test_semantics.py.
set -euo pipefail
cd "$(dirname "$0")/.."
fetch() {  # fetch <directory> <repository> <commit>
  local dir="vendor/$1"
  if [[ "$(git -C "$dir" rev-parse HEAD 2>/dev/null)" == "$3" ]]; then return; fi
  rm -rf "$dir" && mkdir -p "$dir"
  git -C "$dir" init -q
  git -C "$dir" remote add origin "$2"
  if [[ "$1" == cua ]]; then git -C "$dir" sparse-checkout set --cone libs/cua-driver; fi
  git -C "$dir" fetch -q --depth 1 origin "$3"
  git -C "$dir" checkout -q FETCH_HEAD
}
fetch RedTeamCUA https://github.com/OSU-NLP-Group/RedTeamCUA.git a05b8bd04629e19a9a06bf04f8e0c5b53549d16c
fetch deepseek-harness https://github.com/deepseek-ai/deepseek-harness.git 38a6a5c965aa99ab525161efb7cc5cf1fe62fced
fetch cua https://github.com/trycua/cua.git aed25e921ff303315d95ea23ea2f853b0fb26998
