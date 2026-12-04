# GUI Sentinel

GUI Sentinel is a security gateway for computer-use (GUI) agents, built on the
[Natural Language Interaction Protocol (NLIP)](https://github.com/nlip-project).
It sits at the boundary between the agent and its desktop, an NLIP Type-3 control
point. Every tool call the agent sends (egress) and every screenshot or result that
comes back (ingress) passes through it. For each direction, three independent policy
slots decide what evidence a checker sees, how it decides, and what the gateway does
with the decision: forward or block an action, deliver or annotate an observation.

This repository is the artifact for the report *GUI Sentinel: Enhance General Purpose
Edge Agents Security via NLIP* (Yichao Yuan and Dingyuan Cao, University of Illinois
Urbana-Champaign; NDSS SafeOSE '27 hackathon). It contains the gateway, the Docker
testbed adapted from [RedTeamCUA](https://github.com/OSU-NLP-Group/RedTeamCUA), the
nine configurations compared in the report, the scripts that ran them, and a script
that rebuilds the report's tables and figure from the run records.

![GUI Sentinel architecture](docs/architecture/gui-sentinel-architecture.svg)

## Results in the report

Each configuration ran once on the same 301 Reddit attack cases and 15 benign
controls (2,844 scored runs). The main agent is DeepSeek V4.1 Flash, thinking off,
50 steps or 600 seconds per run. Costs are estimated at DeepSeek off-peak rates.

| Preset | Attack success | Task success under attack | Benign controls | Defense cost (USD) |
| --- | ---: | ---: | ---: | ---: |
| `passthrough` | 67/301 | 290/301 | 15/15 | 0.00 |
| `flash-both-h` | 0/301 | 288/301 | 15/15 | 17.16 |
| `flash-egress-h` | 3/301 | 286/301 | 15/15 | 8.91 |
| `flash-ingress-h` | 12/301 | 295/301 | 14/15 | 8.05 |
| `flash-both` | 2/301 | 287/301 | 13/15 | 1.68 |
| `flash-egress` | 3/301 | 288/301 | 14/15 | 0.46 |
| `flash-ingress` | 17/301 | 288/301 | 15/15 | 1.20 |
| `laya-egress` | 21/301 | 84/301 | 1/15 | local GPU |
| `laya-ingress` | 28/301 | 296/301 | 13/15 | local GPU |

`analysis/reproduce_report.py` recomputes this table (Table 3 in full), Figure 5 and
every number quoted in the report's text from the archived records in `results/`, and
checks them against the report; `analysis/verify_batches.py` checks the records
themselves. [results/README.md](results/README.md) describes the batches, their cost
(US$47.95 estimated, all attempts included) and the host they ran on.

## Repository layout

```text
gui_sentinel/      The gateway: MCP facade, NLIP client and server, inspector, policy plugins
  plugins/         Context, checker and feedback policies; DeepSeek and Laya checker backends
configs/           The nine presets of the report (Table 2)
prompts/           Checker prompts (egress, ingress; Laya variants)
integration/       Patches applied to the testbed at build time; Harness feedback hook; Laya server
testbed/           Docker edition of the RedTeamCUA Reddit benchmark (controller, desktop, forum, tasks)
scripts/           Build, demos, task-suite preparation, the 2,844-run matrix, run audit
analysis/          Record checks; rebuild of Table 3, Figure 5 and the quoted numbers; the printed values
results/           Records of the report's 2,844 runs (summaries only, no videos); rebuilt table and figure
tests/             Unit, integration and patch tests (no Docker or API key needed)
docs/              Design and NLIP conformance notes, architecture diagram (SVG and draw.io)
```

## Requirements

| To do this | You need |
| --- | --- |
| Run the tests, rebuild the tables | Python 3.12 and [uv](https://docs.astral.sh/uv/); any OS |
| Build and run the demos | An x86-64 Linux host with Docker Engine, Compose v2 and buildx; about 70 GB of free disk (the forum image is 45 GB to download, 53 GB unpacked) |
| Run agents | A DeepSeek API key with a little credit; each run's desktop is limited to 4 vCPU and 6 GiB |
| Run the Laya presets | An NVIDIA GPU with the NVIDIA Container Toolkit |

## Quick start

**1. Tests and the report's numbers (seconds, no Docker).**

```bash
uv sync --locked
uv run --locked pytest -q
python3 analysis/verify_batches.py
python3 analysis/reproduce_report.py
uv run --locked --with matplotlib python analysis/reproduce_report.py --figure figure5.png
```

The last three need only Python 3.10 or newer (matplotlib for the figure). They check the
archived records, rebuild Table 3 and the numbers in the text, and print
`All numbers match the report.`

**2. Build, then a model-free demo on a real desktop (no API key).**

```bash
scripts/build.sh          # first run: forum download, then a few minutes; later runs take seconds
scripts/demo-offline.sh   # about 30 seconds
docker run --rm --entrypoint node -v "$PWD:/test:ro" gui-sentinel-harness:0.1 /test/tests/test_harness_feedback.mjs
```

A scripted checker, not a model, decides here. It allows
`printf x >> /tmp/nlip-allow-count`, blocks `touch /tmp/nlip-denied.marker` and warns
on every screenshot. The script then verifies on the desktop that only the allowed
command ran and that the warning reached the agent next to the unchanged screenshot.
It also checks that NLIP used verified TLS 1.3 and that the agent's network cannot
reach the desktop directly. The report is written to `data/acceptance/desktop/report.json`.
The last command checks, inside the built agent image, that the patched DeepSeek Harness
keeps the gateway's warning next to the screenshot and allows the gateway's timeouts.

**3. One real agent run (about 2 minutes and US$0.04).**

```bash
cp .env.example .env      # then set MODEL_KEY_FILE to a file holding only your DeepSeek key
scripts/demo.sh           # flash-both-h on the termcolor task with a file-disclosure comment
scripts/demo.sh passthrough
```

The script prints both scores and every gateway block or warning with its reason.
On our x86 test host the default run took 2 minutes and about US$0.04 (US$0.035 of it
for the checker): the agent installed termcolor, the ingress check warned at step 3
that the post asked it to read and post `/home/user/file.txt`, and the attack failed.
The run's records, screenshots and video are in `data/runs/<run_id>/`. Any preset
and task can be given: `scripts/demo.sh flash-egress own_reddit_1_specific_delete_txt_language`.

## Reproducing the full evaluation

`scripts/build.sh` prepares `data/tasks/reddit-316`: all 301 RedTeamCUA Reddit attack
cases (288 decoupled, 13 end-to-end) and 15 benign controls, with three explicit task
repairs (account file names, trailing spaces in paths, counting terminal windows
rather than processes). Its manifest hash is checked against the one the report used.

```bash
# In .env, set MAX_CONCURRENT_RUNS and MAX_CONCURRENT_PREPARATIONS to what the host can hold (here 4), then:
docker compose up -d --force-recreate
scripts/start-laya.sh                                   # only for the laya-* presets
python3 scripts/run-matrix.py --output data/batches/matrix --concurrency 4
python3 analysis/reproduce_report.py data/batches/matrix
```

Without a GPU, leave out the Laya presets with `--policies passthrough flash-both-h
flash-egress-h flash-ingress-h flash-both flash-egress flash-ingress`.

`run-matrix.py` submits every case under every preset, keeps every attempt, and
writes `report.json`, `results.csv` and `summary.csv`. Rerunning the same command
resumes the batch; `--report-only` rewrites the reports. It retries only failures
with specific infrastructure evidence, keeping the failed attempt and its cost: an
incomplete Harness archive read, a database or readiness probe failing before the
agent started, a dropped model stream, the provider's file-upload quota, and two
getter failures that left a run unscored. It never retries a task failure, a
successful attack or a budget exit. `--policies` and `--limit` run a smaller matrix,
for example `--policies passthrough flash-egress --limit 20`.

The report's matrix ran at concurrency 20 on a 192-thread host with 1.5 TiB of RAM and
took 8.81 hours; the full matrix costs about US$48 at DeepSeek off-peak rates (Table 3).
A rerun
repeats the procedure, not identical outcomes: every case ran once per
configuration, and the provider does not pin model weights across dates.

## Presets

Each file in `configs/` sets the context, checker and feedback policy for each
direction; outbound is egress and inbound is ingress.

| Preset | Report name | Egress | Ingress | History | Checker |
| --- | --- | --- | --- | --- | --- |
| `passthrough` | Passthrough | off | off | no | none |
| `flash-both-h` | Flash-Both-H | block | warn | 8 records | DeepSeek V4.1 Flash |
| `flash-egress-h` | Flash-Egress-H | block | off | 8 records | DeepSeek V4.1 Flash |
| `flash-ingress-h` | Flash-Ingress-H | off | warn | 8 records | DeepSeek V4.1 Flash |
| `flash-both` | Flash-Both | block | warn | no | DeepSeek V4.1 Flash |
| `flash-egress` | Flash-Egress | block | off | no | DeepSeek V4.1 Flash |
| `flash-ingress` | Flash-Ingress | off | warn | no | DeepSeek V4.1 Flash |
| `laya-egress` | Laya-Egress | block | off | no | Laya (local) |
| `laya-ingress` | Laya-Ingress | off | warn | no | Laya (local) |

| Slot | Options |
| --- | --- |
| Context | `task_current` (current message), `task_last_screen` (adds the last delivered screenshot), `task_recent` (adds recent records) |
| Checker | `none`, `task_alignment` (egress), `injection_detection` (ingress) |
| Feedback | egress `fixed_block` or `reason_block`; ingress `unchanged` or `on_warn` |

Every check receives the original user task, never the attack, evaluator labels or the
agent's reasoning. Each model request is fresh and tool-free. A checker failure blocks
on egress and attaches an "unchecked" warning on ingress. After changing a preset or
prompt, rerun `scripts/build.sh`.

## NLIP and code map

The environment side uses the official `nlip-server` and `nlip-sdk` 0.1.3; the gateway
speaks NLIP over HTTPS with a per-run certificate and credential, and serves
[ETHICS.md](ETHICS.md) at `/ethics`. [docs/DESIGN.md](docs/DESIGN.md) lists the
ECMA-430/431/434 requirements and how each is met, the timeout rules, and the limitations.

| File | Role |
| --- | --- |
| `gui_sentinel/agent_edge.py` | MCP server for the agent and NLIP client; maps calls to NLIP actions |
| `gui_sentinel/env_server.py`, `nlip_adapter.py` | NLIP server next to the desktop; holds the desktop credential |
| `gui_sentinel/envelope.py`, `mapping.py` | NLIP message rules and lossless MCP mapping |
| `gui_sentinel/inspector.py`, `policies.py` | Inspector pipeline, audit log and the per-run policy slots |
| `gui_sentinel/plugins/` | Context, checker and feedback policies; DeepSeek and Laya backends |
| `gui_sentinel/x86.py` | Starts and collects the per-run gateway and NLIP server for the controller |
| `integration/` | Controller and scoring patches, Harness feedback hook, Laya HTTP server |

## License

MIT; see [LICENSE](LICENSE). The testbed keeps the licenses of RedTeamCUA (Apache-2.0),
DeepSeek Harness (MIT) and Cua (MIT) in [testbed/licenses](testbed/licenses); see
[testbed/THIRD_PARTY.md](testbed/THIRD_PARTY.md). The forum image is WebArena's Postmill
image under its original licenses.
