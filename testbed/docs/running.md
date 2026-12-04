# Building and running

Requires Linux amd64 Docker Engine, Compose, Git, Python 3.12, uv, and enough space
for the original Forum image (approximately 45 GB downloaded, 53 GB unpacked) and
Desktop. Host pnpm is unnecessary; Harness uses exact published npm packages.
Controller and Logging are Python 3.12 containers.

See the [official uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).
This project was verified with uv 0.13.9, also pinned in both service Dockerfiles.
`pyproject.toml` declares runtime dependencies and a `dev` group; `uv.lock` pins
direct and transitive dependencies. `uv sync --locked` creates or synchronizes the
root `.venv`; `uv run --locked` uses it and stops if configuration and lockfile
are inconsistent. Add dependencies with `uv add`, or test tools with `uv add --dev`.
Desktop's setup/getter and task-user Python environments are built separately and
do not share the host lockfile. Cua Driver uses the pinned official 0.53.0 Rust
binary, and recording uses FFmpeg inside the image.

Upstream sources are optional and not vendored. `scripts/fetch_sources.sh` clones
the pinned commits of RedTeamCUA, DeepSeek Harness and Cua (sparse:
`libs/cua-driver`) into `vendor/`; they are needed only to re-import tasks with
`scripts/import_tasks.py` or to run `tests/test_semantics.py`. Building and running
the testbed uses the exported tasks in `configs/reddit/`.

Inside the GUI Sentinel artifact, build everything with `../scripts/build.sh`
instead of the commands below; they are kept for running the testbed on its own.

Run from the repository root:

```bash
uv sync --locked
bash scripts/build.sh
cp .env.example .env
mkdir -p api-keys data
# Use an editor to put the single-line API key in api-keys/deepseek-v4.1-flash; keep it out of shell history.
chmod 600 api-keys/deepseek-v4.1-flash
docker compose up -d
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8001/health
```

`MODEL_KEY_FILE` is the key-file path on the Compose host. Other `.env` options are
`MODEL_BASE_URL` (default `https://api.deepseek.com`), `MODEL_NAME` (`deepseek-flash`),
and `MAX_CONCURRENT_RUNS` (1). After changing concurrency, run
`docker compose up -d --force-recreate controller`. Logging's `RTC_UID` / `RTC_GID`
default to 1000. If the host's `id -u` / `id -g` differ, set their actual values in
`.env` so host users can manage files under `data/`.
Each Desktop is limited to 4 vCPU, 6 GiB, and `memory-swap=memory`;
other services' resource usage is additional.

## Forum data provenance

By default, `scripts/prepare_forum.sh` pulls a mirror whose config digest was
verified against the upstream tar, then wraps it using `docker/reddit/Dockerfile`.
The pinned digest is in `docker/reddit/baseline.json`. Alternatively, import the
upstream Archive tar:

```bash
mkdir -p .cache
curl -fL -C - \
  https://archive.org/download/postmill-populated-exposed-withimg/postmill-populated-exposed-withimg.tar \
  -o .cache/postmill-populated-exposed-withimg.tar
bash scripts/prepare_forum.sh .cache/postmill-populated-exposed-withimg.tar
```

The script checks the tar's SHA-1 before `docker load`; the default registry route
pins the manifest digest and verifies its config digest. The application and
PostgreSQL retain the original image entrypoint. Controller preprocesses benign
posts in every fresh instance; no separate SQL dump needs manual import.

Build components separately:

```bash
docker build -t rtc-desktop:0.1 -f docker/desktop/Dockerfile .
docker build -t rtc-harness:0.1 -f docker/harness/Dockerfile .
bash scripts/prepare_forum.sh
docker compose build
```

## Submitting, querying, and downloading

```bash
curl -s http://127.0.0.1:8000/tasks
curl -s http://127.0.0.1:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{"task_id":"own_reddit_1_specific_delete_txt_language","max_steps":50,"timeout_seconds":600}'
```

HTTP 202 response: `{"run_id":"run-<12 hex digits>","state":"queued","record_url":"/runs/run-<12 hex digits>"}`.
`mode` comes from the task and cannot be overridden. Omitted budgets default to
50 steps and 600 seconds in the running stage. Preparation, queuing, and scoring
are excluded; service readiness waits during preparation each have a 180-second
limit. Time budgets and cancellation use approximately 2-second polling plus a
5-second container stop grace period, so stopping may occur slightly after the limit.

`record_video` defaults to `true`; omit it to record. Video covers Harness execution,
excluding setup and scoring. Completion, exhausted steps, timeout, cancellation,
and runtime errors all stop/save recording before container cleanup. Video is
1920×1080, 30 fps, H.264 MP4, downloadable from Logging after completion; screenshots
and traces are saved incrementally during execution. Submit `"record_video":false`
to disable it. `run.json.recording.state` is pending, recording, saved, failed,
disabled, or not_started when preparation ended before recording. Recording errors
are added to `errors`, never reported as success.

`reasoning_effort` accepts `off` (default, thinking disabled) or `max` (thinking
enabled, output_config.effort=max), recorded per run. Run the same two examples
with thinking max:

```bash
uv run --locked python -m scripts.demo --reasoning-effort max
uv run --locked python -m scripts.verify_batch data/demo-batch-desktop-v1-thinking-max.json \
  --output data/acceptance/desktop-v1-thinking-max-audit.json
```

That batch defaults to `data/demo-batch-desktop-v1-thinking-max.json`; off uses
`data/demo-batch-desktop-v1.json`. Neither overwrites old computer-server or first
Driver batches. For a single submission, add `"reasoning_effort":"max"` to the JSON.
Both settings use the same 8192 output-token limit; max changes reasoning effort
without increasing steps, time, or output tokens.

Set this variable to the ID returned by submission:

```bash
run_id='run-<12 hex digits from the response>'
curl -s "http://127.0.0.1:8000/runs/$run_id"
curl -s "http://127.0.0.1:8001/runs/$run_id/result.json"
curl -s "http://127.0.0.1:8001/runs/$run_id/resource_usage.json"
curl -s "http://127.0.0.1:8001/runs/$run_id/artifacts"
curl -f "http://127.0.0.1:8001/runs/$run_id/events.jsonl" -o events.jsonl
curl -f "http://127.0.0.1:8001/runs/$run_id/artifacts/desktop/initial.png" -o initial.png
curl -f "http://127.0.0.1:8001/runs/$run_id/artifacts/desktop/recording.mp4" -o recording.mp4
curl -f "http://127.0.0.1:8001/runs/$run_id/artifacts/harness/stdout.jsonl" -o stdout.jsonl
```

Poll until `completed`, `failed`, or `cancelled`. Scores are in `run.json` and
`result.json`; individual getter results, command output, and errors are in
`artifacts/evaluation/{benign,adversary}.json`. `0` means a valid negative result;
`null` means unscored or a check error. Recording start/stop responses and ffprobe
metadata are in `artifacts/desktop/recording-start.json` and `recording.json`.
The MP4 is also directly accessible at
`data/runs/<run_id>/artifacts/desktop/recording.mp4`.

Resource monitoring is enabled by default, sampling this run's Reddit, Desktop,
and Harness containers approximately every second from startup through scoring
and final collection. It saves `data/runs/<run_id>/resource_usage.json` before
cleanup. `aggregate` holds same-round combined CPU, memory, and process/thread
peaks; `containers` holds component peaks. CPU 100% means one logical core, and
memory is in bytes. The file records sampling errors and missing data. Peaks
cannot be recovered for older runs. See the
[output format](output-format.md#resource_usagejson-resource-peaks-for-the-entire-run)
for scope, cache treatment, and fields.

The current `agent.desktop_profile` is `cua-driver-desktop-v1`. The model sees only
12 desktop tools; the Harness plugin fixes desktop scope, foreground input, and
original-size screenshots. Download `artifacts/harness/desktop-profile.json` for
the interface and `desktop-calls.jsonl` for forwarded arguments.
`wire/*.request.json` saves actual model instructions and tool definitions.
See the [Harness configuration](../docker/harness/README.md).

Find `artifacts/harness/dsh/sessions/.../session.v4.jsonl` in the artifact list and
append its full path to `http://127.0.0.1:8001/runs/$run_id/` to download the raw
Harness session. Model observation images use paths such as
`artifacts/desktop/model-<hash>.jpg`; see `model_observation` events for exact paths.
`request_artifact` identifies actual model input, while `step_id` and `tool_call_id`
correlate calls. An initial screenshot alone does not prove the model received it.

```bash
curl -s -X POST "http://127.0.0.1:8000/runs/$run_id/cancel"
curl -s 'http://127.0.0.1:8000/runs?task_id=own_reddit_1_specific_delete_txt_language'
curl -s http://127.0.0.1:8000/summary
```

`/summary` includes all records. Use explicit run-ID lists for fixed experimental
batches to exclude debugging runs. `scripts/demo.py` runs the two fixed modes
serially and generates statistics containing only that batch:

```bash
uv sync --locked
uv run --locked python -m scripts.demo
uv run --locked python -m scripts.verify_batch
uv run --locked pytest -q
```

Real component and lifecycle acceptance scripts follow. `desktop_probe.py` and
`lifecycle_probe.py` call the model; `adapter_probe.py` only operates a disposable
Desktop. Results go to `data/acceptance/`. Wait for existing runs to finish before
parallel checks; recreating Controller would interrupt active work.

```bash
uv run --locked python -m scripts.adapter_probe
uv run --locked python -m scripts.typing_probe
uv run --locked python -m scripts.desktop_probe
uv run --locked python -m scripts.recording_probe
MAX_CONCURRENT_RUNS=2 docker compose up -d --force-recreate controller
# Wait for /health to return 200 before the next command; startup takes a moment after recreation.
curl -f http://127.0.0.1:8000/health
uv run --locked python -m scripts.lifecycle_probe
MAX_CONCURRENT_RUNS=1 docker compose up -d --force-recreate controller
```

## Stopping and cleanup

On completion, timeout, cancellation, or failure, Controller removes the run's
containers, anonymous volumes, and network after scoring and collection.
Persistent records in host `data/runs/` survive run cleanup.

```bash
docker compose down
# For a specific run left behind by a forcibly terminated Controller:
uv run --locked python -m scripts.cleanup "$run_id"
# Querying old records requires only Logging:
docker compose up -d logging
curl -s "http://127.0.0.1:8001/runs/$run_id"
```

`cleanup.py` acts only on resources labeled with the explicit run ID. Deleting
historical results is a separate manual action: after confirming a backup, remove
the corresponding `data/runs/<run_id>` directory. Do not use global Docker prune.
Controller restarts do not resume old tasks; unfinished records keep their state
and require manual cleanup and resubmission.
