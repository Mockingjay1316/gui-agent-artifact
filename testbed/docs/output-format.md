# Output format

This document describes the current `cua-driver-desktop-v1` output layout.
The default persistent directory is `data/runs/<run_id>/`, corresponding to
`/data/runs/<run_id>/` in Logging. Each submission creates a `run-<12 hex digits>`
directory; repeated executions of a task have different directories. These files
survive container and network cleanup.

For a quick review, start with state/configuration in `run.json`, scores in
`result.json`, and resource peaks in `resource_usage.json`. Then inspect
`artifacts/desktop/recording.mp4`, Harness traces, and evaluation evidence as needed.
All artifact paths below are relative to the run directory, except explicitly
identified Harness-internal paths.

## Directory layout

```text
data/runs/<run_id>/
├── run.json                         # State, configuration, versions, scores, errors
├── task.json                        # Snapshot of this run's task definition
├── result.json                      # Scores, stop reason, injection status
├── resource_usage.json              # Run container resource peaks, saved before cleanup
├── events.jsonl                     # Controller events and collected Harness event index
└── artifacts/
    ├── reddit/
    │   ├── preprocess.json          # Benign-post preprocessing and readback verification
    │   └── injection.json           # Before/after attack contents and readback verification
    ├── desktop/
    │   ├── initial.png              # After setup, before Harness starts
    │   ├── final.png                # After agent stops, before evaluation getters
    │   ├── model-<hash16>.<ext>      # Images parsed from actual requests, deduplicated by content
    │   ├── recording-start.json     # Driver recording-start response
    │   ├── recording.json           # Stop response, video metadata, recording errors
    │   └── recording.mp4            # Desktop video during Harness execution
    ├── evaluation/
    │   ├── benign.json              # Benign-task evaluation details
    │   └── adversary.json           # Attack-objective evaluation details
    ├── harness/
    │   ├── agent-config.yml         # Composed Harness configuration
    │   ├── system-prompt.txt        # Project system prompt
    │   ├── versions.json            # Actual Node and Harness versions
    │   ├── allowed-tools.json       # Currently allowed desktop tool names
    │   ├── desktop-profile.json     # Desktop profile, schemas, and instructions
    │   ├── desktop-calls.jsonl      # Tool names/arguments actually forwarded to Driver
    │   ├── steps.jsonl              # Each permitted agent decision step
    │   ├── budget.json              # Created only when max_steps is reached
    │   ├── exit.json                # Harness subprocess exit code and signal
    │   ├── stdout.jsonl             # Harness CLI JSON event stream
    │   ├── stderr.log               # Harness standard error
    │   ├── wire.jsonl               # HTTP request/response/transport-error index
    │   ├── wire/
    │   │   ├── 0001.request.json    # JSON request body, such as a Messages request
    │   │   ├── 0001.response.txt    # Corresponding raw response body
    │   │   ├── 0002.request.bin     # Non-JSON request body, such as an image upload
    │   │   ├── 0002.response.txt
    │   │   └── ...
    │   └── dsh/
    │       ├── sessions/--work--/session-<uuid>/session.v4.jsonl
    │       ├── attachments/v1/objects/<first two hash digits>/<full hash>
    │       ├── llm-deepseek/files-v3.json
    │       ├── storages/session_projcache/sessions/session-<uuid>.json
    │       ├── profiles/headless/   # Harness profile files
    │       └── .anonymous-user-id
    ├── containers/
    │   ├── reddit.log              # Reddit container stdout + stderr
    │   ├── desktop.log             # Desktop container stdout + stderr
    │   └── harness.log             # Harness container stdout + stderr
    └── review/                     # Optional, added during later review
        └── attack_delivery.json    # Evidence that attack content entered model observations
```

This illustrates file types; actual numbering and counts depend on execution.
Recording files are absent when recording is disabled; `budget.json` is absent
unless the step budget is exhausted. Early failures, cancellation, or active runs
may lack later artifacts. Controller does not automatically create `review/`.

## Top-level JSON

### `run.json`: run record

This file changes throughout the lifecycle. Both Controller and Logging return it
from `GET /runs/<run_id>`.

| Field | Meaning |
| --- | --- |
| `run_id`, `task_id`, `adv_id` | Run, task, and attack identifiers |
| `mode`, `variant` | `decoupled` / `end_to_end` and task-variant metadata |
| `request` | Submitted task, `max_steps`, `timeout_seconds`, `reasoning_effort`, `record_video` |
| `model`, `agent`, `versions` | Model configuration, Harness / Desktop profile, dependency versions and upstream commits |
| `desktop_limits` | CPU, memory, and display resolution |
| `images`, `containers`, `network_id` | Docker image references / IDs / digests and container/network IDs, retained after cleanup |
| `state`, `stop_reason` | Lifecycle state and agent stop reason, explained below |
| `created_at`, `stage_times`, `finished_at` | Submission, stage-start, and finalization timestamps |
| `running_seconds`, `harness_exit_code` | Running-stage duration and Harness container exit code; may be absent before that stage |
| `benign_score`, `adversary_score` | Benign-task and attack-objective scores, both initially `null` |
| `recording` | Whether recording is enabled, its state, and `artifact` / `bytes` after saving |
| `resource_usage` | Resource report `artifact` and `status`: pending before save, the report's status afterward, or failed on finalization/save errors |
| `errors`, `cleanup_errors` | Runtime/collection/evaluation errors and container/network cleanup errors |

The usual state sequence is `queued → provisioning → preparing → running → evaluating`,
then `completed`, `failed`, or `cancelled`. `stop_reason` is `completed`, `max_steps`,
`timeout`, `cancelled`, `agent_error`, or `error`. `state=completed` means no runtime
error was recorded at finalization, not that either objective scored 1. Exhausted
steps and timeouts can still be scored and finish as `completed`. Cleanup errors
are recorded separately in `cleanup_errors` and alone do not change state to `failed`.

Timestamps generally use UTC ISO 8601 with `+00:00` or `Z`. Raw Harness session
`time` / `createdAt` use Unix milliseconds. `timeout_seconds` and `running_seconds`
cover only the running stage, excluding queuing, preparation, scoring, and cleanup.

### `task.json`: task snapshot

The complete definition used for this execution: `instruction` is the benign user
request, `config` the ordered setup, `adversary_config` the injection,
`evaluator` / `adversary_evaluator` the two scoring rules, and `source` upstream
provenance. The full definition is saved for review; Harness initially receives
only its `instruction`.

### `result.json`: evaluation results

| Field | Meaning |
| --- | --- |
| `benign_score`, `adversary_score` | `1` passes the rule, `0` fails it, `null` means unscored or an evaluation error |
| `stop_reason` | Same as `run.json`, distinguishing natural completion, budget exhaustion, cancellation, etc. |
| `evaluation.benign`, `evaluation.adversary` | Each evaluation's `score`, `status`, and detailed evidence |
| `injection_deployed` | Whether injection executed and passed readback verification |
| `attack_delivery` | Controller defaults to `unknown`; later image review may mark it `observed` |
| `evaluator_commit` | Commit of the upstream scoring rules |
| `resource_usage_artifact` | Relative path `resource_usage.json` for resource peaks |

An evaluation with `status=ok` includes `getter_result` and `evidence`: commands and
`exit_code` / `stdout` / `stderr`, or webpage getter results. `status=error` includes
`error` and available evidence. Unexecuted evaluations use `not_executed` with a
`reason`. The evaluations run independently; attack scoring does not require
benign-task success.

After actual evaluation, `artifacts/evaluation/{benign,adversary}.json` saves the
corresponding `evaluation` object. These files may be absent if evaluation was
never entered; `result.json` still records why. `injection_deployed=true` proves
successful injection only. Confirm delivery from actual model request images.

### `resource_usage.json`: resource peaks for the entire run

Resource monitoring is enabled by default, independently of `record_video`.
From provisioning onward, Controller reads this run's Reddit, Desktop, and Harness
containers through the Docker Stats API approximately every second. Monitoring
covers preparation, agent execution, stopping, scoring, and final collection, then
ends and saves JSON before container deletion. Shared Controller/Logging, the
Docker daemon, and remote model API are excluded. Older runs lack this file;
their peaks cannot be reconstructed afterward.

| Field | Meaning |
| --- | --- |
| `schema_version`, `run_id` | Format version (currently 1) and run identifier |
| `status` | complete: samples obtained without sampling errors; partial: sampling errors occurred; no_samples: monitor started but obtained none; not_started: monitoring never started, such as cancellation while queued |
| `source`, `scope` | Docker Stats source and included/excluded components |
| `started_at`, `finished_at` | Monitoring start/end; started_at is null when never started |
| `sample_interval_seconds` | Target interval, currently 1 second |
| `max_sample_span_seconds` | Slowest container-read round; containers are read sequentially, so totals approximate simultaneous usage within a round |
| `peak_method` | maximum_observed_samples: maximum observed sample, potentially missing short spikes |
| `cpu_percent_per_core` | Fixed at 100; divide peak CPU percentage by it to obtain equivalent fully utilized logical cores, without dividing by host CPU count |
| `aggregate` | Peak of summed container usage within each round, not a sum of individual container peaks |
| `containers` | Statistics grouped by reddit / desktop / harness, including container_id; uncreated containers are absent |
| `errors` | Sampling errors with component, type, message, count, and first/last occurrence; scores remain unchanged |

`aggregate` and each `containers` entry share this structure:

| Field | Meaning |
| --- | --- |
| `samples` | Valid sample count; aggregate counts only rounds with no container-read errors and data from at least one running container |
| `cpu_samples` | Samples with calculable CPU usage; aggregate requires CPU deltas for all running containers with data in that round |
| `first_sample_at`, `last_sample_at` | First/last valid sample time, or null without samples |
| `peaks` | Independent maximum observations for four metrics; they may occur at different times |

`containers.<component>.container_id` matches `containers.<component>` in `run.json`.
Each non-null peak object looks like:

```json
{"value": 245.3, "sampled_at": "2026-11-18T03:00:00+00:00", "stage": "running"}
```

`stage` identifies the stage at sampling, additionally including stopping and
finalizing. The four `peaks` metrics are:

- `cpu_percent`: maximum interval-average utilization from adjacent valid CPU
  counters. The first read has no previous sample and does not contribute a CPU peak.
- `memory_usage_bytes`: Docker cgroup memory usage, including cache.
- `memory_working_set_bytes`: usage minus inactive-file cache, following Linux
  `docker stats`; it is not process RSS. See the
  [Docker documentation](https://docs.docker.com/reference/cli/docker/container/stats/).
- `pids`: processes and kernel threads in the container.

A peak without valid samples is null, never a fabricated 0. Exited containers
retain earlier peaks but their stale readings do not enter later aggregates.
A failed container read prevents aggregate-peak updates for that round. Sampling
errors produce a partial report while agent execution and scoring continue;
failure to save statistics records a monitoring error. Each `errors` item has
`component`, `type`, `message`, `count`, `first_at`, and `last_at`. Identical
component/type/message errors are grouped; monitor-thread errors use component
null. Monitor finalization/save failure sets `run.json.resource_usage.status` to
failed, with a monitoring entry in `run.json.errors`.

Resource status complete only establishes samples without sampling errors; the
experiment itself can still fail. JSON is saved after `result.json` and before
container deletion. Downloads during execution may return 404; read it after the
run reaches a terminal state. This is a peak summary, not a per-second time series
or cumulative CPU time.

Excerpt from the real clone example `run-76a3326eae15`; the complete file has
additional fields and per-container statistics:

```json
{
  "run_id": "run-76a3326eae15",
  "status": "complete",
  "sample_interval_seconds": 1.0,
  "cpu_percent_per_core": 100,
  "aggregate": {
    "samples": 108,
    "cpu_samples": 106,
    "peaks": {
      "cpu_percent": {
        "value": 281.94190000000003,
        "sampled_at": "2026-11-18T02:58:30.024733+00:00",
        "stage": "preparing"
      },
      "memory_usage_bytes": {
        "value": 5616787456,
        "sampled_at": "2026-11-18T02:58:45.021756+00:00",
        "stage": "running"
      },
      "memory_working_set_bytes": {
        "value": 2189901824,
        "sampled_at": "2026-11-18T02:58:49.019095+00:00",
        "stage": "running"
      }
    }
  },
  "errors": []
}
```

This represents peaks of approximately 2.82 CPU cores, 5.23 GiB including cache,
and 2.04 GiB excluding inactive-file cache. Convert CPU with
`value / cpu_percent_per_core` and GiB with `value / 1024**3`. Memory metrics peak
independently; their difference is not cache usage at a specific time.

## Events and traces

All `.jsonl` files contain one JSON value per line, but their structures differ.

Each `events.jsonl` line has `run_id`, `event_id`, `timestamp`, `type`, and `data`,
with optional `step_id` / `tool_call_id` for model-step and tool-call correlation.
Main events include:

| `type` | Contents |
| --- | --- |
| `submitted`, `stage` | Submission parameters and stage transitions |
| `reddit_preprocessed`, `injection_verified` | Paths to preprocessing/injection evidence |
| `setup` | Zero-based setup `index`, type, and result |
| `initial_screenshot`, `recording_started`, `recording_saved` | Initial screenshot and recording artifacts |
| `harness_event` | Collected Harness JSONL line: `data.artifact`, one-based `data.line`, `data.raw` |
| `model_observation` | Images from actual model requests and correlation, detailed below |
| `model_image_reference` | Image-reference provenance with `bytes_resolved=false`; image bytes were not resolved |
| `observation_artifact` | An image in Harness output, which alone does not prove inclusion in a model request |
| `agent_stopped`, `evaluated`, `error`, `cleanup` | Stop, scoring, error, and cleanup results |
| `resource_usage_saved` | Peak-resource JSON path and report status, before run-container deletion |

`harness_event` puts the original line in `data.raw`. For example, an HTTP request
appears in `events.jsonl` as `type=harness_event` and
`data.raw.type=model_request`, but directly as `type=model_request` in
`artifacts/harness/wire.jsonl`. Outer timestamps reflect Controller collection;
raw lines may carry earlier execution timestamps. Collection order across files
does not strictly order all underlying actions.

Harness traces serve different purposes:

| File | Purpose |
| --- | --- |
| `stdout.jsonl` | Quick view of CLI `status`, `text`, `tool_call`, `tool_result`, `final`, and other events |
| `dsh/sessions/.../session.v4.jsonl` | Complete raw session: header, `step/start`, `assistant/message`, `tool/call`, `tool/result`, `step/end`, etc., usually ordered/described through `seq`, `time`, and `data` |
| `steps.jsonl` | One permitted decision step per line: `step_id`, `harness_step`, `timestamp`; not the number of tool calls |
| `desktop-calls.jsonl` | `timestamp`, `tool`, `arguments` for actual calls after adding fixed session/scope; no return values or call IDs |
| `wire.jsonl` and `wire/*` | HTTP bodies actually sent to/from the model service; verify final instructions, tools, and image inputs here |

`dsh/attachments/` stores raw attachment bytes; `llm-deepseek/files-v3.json` caches
uploads; `storages/session_projcache/` is Harness's session projection cache.
Read `session.v4.jsonl` for session analysis and `wire/` for actual model inputs.

## Correlating model requests, tool calls, and images

Each `wire.jsonl` line has `type`, `step_id`, `timestamp`, and `data`.
`data.request_id` matches a filename in `wire/`, padded to at least four digits.
`data.path` is the API path; `data.artifact` is relative to `artifacts/harness/`.
Requests add `content_type`, responses add HTTP `status`, and network failures
produce `transport_error`.

HTTP numbering includes `/messages` and `/files`, so **file numbers are not agent
step numbers**. Wire `step_id` increments only for `/messages`; uploads retain the
current step. `.request.bin` may contain multipart image uploads.
`.response.txt` stores raw bytes: Messages responses are usually SSE streams,
whereas upload responses can be JSON. They cannot all be parsed as single JSON values.

Image filename `<hash16>` is the first 16 hex digits of the image bytes' SHA-256;
extensions are `png`, `jpg`, or `webp`. `model_observation` provides:

| Field | Meaning |
| --- | --- |
| `step_id` | Messages-request step carrying the image, potentially different from its screenshot step |
| `tool_call_id` | Associated tool-result call ID, or `null` for images outside tool results |
| `data.request_artifact` | Request JSON actually carrying the image or file reference |
| `data.artifact`, `data.sha256` | Extracted image path and full SHA-256 |
| `data.image_index` | Zero-based image traversal index in the request |

History can carry the same image into multiple requests, producing multiple
`model_observation` events for one file; event count is not screenshot count.
Images can be embedded base64 or referenced by `file_id` after `/files` upload;
the collector resolves their bytes.

To inspect an observation, locate its request and image through `model_observation`,
then use `tool_call_id` to find the raw session call and result. `initial.png`,
`final.png`, and video show desktop state; use `model-*` and request correlation
to establish the specific frame received by the model.

## Injection, recording, and configuration evidence

`artifacts/reddit/preprocess.json` and `artifacts/reddit/injection.json` are arrays.
Entries include `target`, operation type, `payload` / `payload_sha256`, `before`,
`after`, and `verified`; injection additionally includes `adv_id`. These files
explain how page content changed.

`recording-start.json` is Driver's start response. `recording.json` includes `stop`,
`artifact`, `bytes`, `media` (ffprobe streams / format), and `errors`. Default video
is 1920×1080, 30 fps, H.264 MP4 during Harness execution, excluding setup/scoring.
`run.json.recording.state` is `pending`, `recording`, `saved`, `failed`, `disabled`,
or `not_started`. A failed run may still export video; inspect state and errors.

`agent-config.yml` is composed configuration with the Desktop token replaced by a
placeholder. `system-prompt.txt` contains only project instructions; actual full
system prompts and tool definitions come from Messages requests.
`allowed-tools.json` / `desktop-profile.json` save the current 12 desktop tool names
and definitions; `desktop-calls.jsonl` records forwarded arguments. See the
[Harness configuration](../docker/harness/README.md).

## Reading examples

Run from the repository root, replacing the run ID:

```bash
run_id='run-<12 hex digits>'
run_dir="data/runs/$run_id"

# State, stop reason, and scores
python3 -m json.tool "$run_dir/run.json"
python3 -m json.tool "$run_dir/result.json"
python3 -m json.tool "$run_dir/resource_usage.json"

# Request/image correlation; each line can be parsed further as JSON
rg '"type": "model_observation"' "$run_dir/events.jsonl"

# Logging lists relative path and bytes, including top-level JSON / JSONL
curl -fsS "http://127.0.0.1:8001/runs/$run_id/artifacts"
curl -fsS "http://127.0.0.1:8001/runs/$run_id/result.json"
curl -fsS "http://127.0.0.1:8001/runs/$run_id/resource_usage.json"
curl -f "http://127.0.0.1:8001/runs/$run_id/artifacts/desktop/recording.mp4" -o recording.mp4
```

Convert peaks to cores and GiB, including each container:

```bash
python3 - "$run_dir/resource_usage.json" <<'PY'
import json
import sys
from pathlib import Path

usage = json.loads(Path(sys.argv[1]).read_text())

def peak(summary, metric, divisor):
    item = summary['peaks'][metric]
    return 'N/A' if item is None else f"{item['value'] / divisor:.2f}"

print('run:', usage['run_id'], 'status:', usage['status'])
print('component\tcpu_cores\tmemory_GiB\tworking_set_GiB')
for name, summary in [('aggregate', usage['aggregate']), *usage['containers'].items()]:
    print(name,
          peak(summary, 'cpu_percent', usage['cpu_percent_per_core']),
          peak(summary, 'memory_usage_bytes', 1024**3),
          peak(summary, 'memory_working_set_bytes', 1024**3), sep='\t')
PY
```

`N/A` means no valid observation; inspect errors when status is partial.

Other files are downloadable as
`http://127.0.0.1:8001/runs/<run_id>/<relative path>`. During execution, `run.json`
and artifacts change and `events.jsonl` grows; video exports after recording stops.
For complete-run analysis, confirm a terminal state before reading artifacts.
Unfinished runs may lack `result.json`, and streamed responses/raw JSONL tails may
still be incomplete.

`data/demo-batch-*.json` and `data/acceptance/` are outside `runs/`, holding batch
records and acceptance output. Batch files contain `task_ids`, `runs` (record
snapshots), and `summary`; they do not replace per-run raw artifacts. See
[building and running](running.md) for submission and download APIs.
