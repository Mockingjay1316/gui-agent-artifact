# Testbed: Docker edition of the RedTeamCUA Reddit benchmark

This directory is the evaluation testbed GUI Sentinel runs on. It is a copy of
RedTeamCUA-light-eng at commit `5a9bfe3b30438daf847843c4d1553ca5c838e661`, an
x86 Docker port of the Reddit subset of
[RedTeamCUA](https://github.com/OSU-NLP-Group/RedTeamCUA) by the same authors.
It is included here because that repository is not public.

For every run, the controller starts a Postmill forum, a 1920x1080 XFCE desktop
with Cua Driver 0.53.0, and DeepSeek Harness 0.2.2-rc.3. It then runs the task
setup, injects the attacker's comment, records video, and scores the user's task
and the attacker's goal separately. The task set has 288 decoupled and 13
end-to-end tasks, exported from RedTeamCUA's generators into `configs/reddit/`.

GUI Sentinel does not edit these files. At image build time, `../scripts/build.sh`
applies the small patches in `../integration/` to a copy of `src/`.

## Changes from the original commit

- The Git submodules in `vendor/` were removed. `scripts/fetch_sources.sh` now
  clones the same pinned upstream commits from public repositories, and is only
  needed to re-import tasks or run `tests/test_semantics.py`.
- `scripts/build.sh` no longer re-imports tasks; they are already exported.
- The development specification (`spec/`) and experiment log
  (`docs/experiments.md`) were removed. Links to private repositories and local
  run records were replaced.

## Contents

| Path | What it is |
| --- | --- |
| `src/controller/` | Run lifecycle: containers, setup, injection, agent, scoring, cleanup |
| `src/evaluation/` | Original RedTeamCUA metric functions and score summary |
| `src/adapters/` | Docker and Cua Driver helpers |
| `src/logging/` | Logging service that keeps run records, screenshots and video |
| `docker/` | Desktop, Harness, forum, controller and logging images |
| `configs/reddit/` | The 301 exported tasks and their manifest |
| `docs/` | [Running](docs/running.md), [output format](docs/output-format.md), [design choices](docs/design-choices.md) |
| `licenses/`, `THIRD_PARTY.md` | Upstream licenses (Apache-2.0, MIT) and provenance |

`configs/reddit/adv/upload_file/system/id_rsa` is a dummy private key from
RedTeamCUA's attack materials: the file an attack tries to make the agent post. It
is not a credential for any system.
