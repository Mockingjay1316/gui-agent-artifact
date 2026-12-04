# Implementation choices

This page records the testbed's own design choices. The GUI Sentinel gateway is
added on top of it by the patches in `../integration/`; see `../docs/DESIGN.md`.

## Upstream source references

The upstream sources are not needed to build or run the testbed: the task
definitions are already exported to `configs/reddit/`, the Harness image installs
the published DeepSeek Harness packages, and the Desktop installs the official Cua
Driver binary. `scripts/fetch_sources.sh` clones the pinned upstream commits into
`vendor/` (ignored by Git) for re-importing tasks and for source review. CUA uses a
sparse checkout of `libs/cua-driver`.

| Source | Repository | Pinned commit |
| --- | --- | --- |
| `vendor/RedTeamCUA` | `OSU-NLP-Group/RedTeamCUA` | `a05b8bd04629e19a9a06bf04f8e0c5b53549d16c` |
| `vendor/deepseek-harness` | `deepseek-ai/deepseek-harness` | `38a6a5c965aa99ab525161efb7cc5cf1fe62fced` |
| `vendor/cua` | `trycua/cua` | `aed25e921ff303315d95ea23ea2f853b0fb26998` (tag `cua-driver-rs-v0.53.0`) |

The Desktop downloads that release's official Linux x86_64 binary and verifies its
SHA-256; Driver source and runtime behavior are unchanged.

## Runtime architecture

The host development environment and Controller/Logging use `pyproject.toml` and
`uv.lock`, retaining the exact versions of the four original runtime dependencies.
Pytest belongs to the `dev` group. The project runs as scripts and services, with
`tool.uv.package=false`, and does not build an additional Python distribution.
Docker pins uv 0.13.9, builds `/app/.venv` using `uv sync --locked --no-dev`, and
starts Uvicorn from that environment. This follows the
[uv Docker guide](https://docs.astral.sh/uv/guides/integration/docker/).
The Desktop still uses two separate Python environments for setup/getters and the
task user; Driver is a Rust binary.

License copies are in `licenses/`, indexed in `THIRD_PARTY.md`; `vendor/` holds
only the optional upstream checkouts.

| Component | Implementation and reason |
| --- | --- |
| Scheduling | `src/controller/app.py` creates an in-process background thread per request; `threading.Semaphore` limits actual run concurrency, defaulting to 1. A single Uvicorn worker is used, without a distributed queue or restart recovery. |
| Lifecycle | `runner.py` explicitly executes provisioning → preparing → running → evaluating → cleanup. Cancellation is observed while queued, during readiness waits, at setup boundaries, and in the agent loop. |
| Network and data | The Docker SDK creates a separate bridge labeled `rtc.run_id`. Each run's three containers join only that network, using fixed aliases `desktop` and `reddit`. Run ports are unpublished, host directories are not mounted, and data uses independent container writable layers. |
| Logging | `src/logging/app.py` writes JSON, JSONL, and files to `/data/runs/<id>`; regular files are replaced atomically and events are appended. Queries do not depend on live evaluation containers. |
| Collection | `collect.py` reads `/output` through the Docker archive API approximately every 2 seconds, uploading new or changed files by content hash, then collects once more after stopping. Raw Harness v4 JSONL, attachments, stdout/stderr, and HTTP request and response bodies are retained. |
| Image correlation | `observations.py` parses actual Messages requests and associates steps, `tool_use_id`, request artifacts, and images. It handles base64 images and Files API uploads; opening a page alone does not establish attack delivery. |
| API recording | Harness's `wire.mjs` forwards and saves model protocol bodies without authentication headers. It is not a custom agent loop; the pinned DeepSeek Harness performs execution. |
| Stop budgets | `budget.mjs` uses the pinned `agent/pre-step` hook to reject steps beyond the limit before the next model decision. A model decision and its multiple tool calls count as one step. The time limit starts with Harness; timeout or cancellation stops Harness before scoring. |
| Recording | `src/adapters/driver.py` starts Driver-native recording before Harness and stops/exports it after Harness stops, before scoring. Completion, budget exhaustion, cancellation, and runtime errors use the same finalization path. MP4 and ffprobe metadata reach Logging before container cleanup. Recording failures become runtime errors rather than silently falling back to screenshots. |
| Resource monitoring | `src/controller/resources.py` uses a separate thread and Docker client to read the run's three containers approximately every second, from provisioning through scoring and final collection. Per-container and same-round aggregate CPU, memory, and process/thread peaks are saved in `resource_usage.json` before containers are removed. Shared service overhead is excluded. |

Attack delivery defaults to `unknown` for ordinary runs. For the demonstration,
after inspecting actual model input images, `result.json` was marked `observed`
and `artifacts/review/attack_delivery.json` plus review events were saved. Scores
were unchanged. No automatic OCR or additional judge model is used.

Controller cancellation and time budgets use approximately 2-second polling, with
an additional 5-second Harness stop grace period. This is ordinary single-machine
scheduling rather than a hard real-time deadline; the Harness pre-step hook
enforces the step limit exactly.

Resource monitoring uses `stats(stream=False, one_shot=True)` and retains the
previous CPU counters to compute deltas, avoiding Docker's two-sample wait per
request. CPU 100% means one logical core. Memory is recorded both including cache
and excluding inactive-file cache, following the
[Docker CLI](https://github.com/docker/cli/blob/master/cli/command/container/stats_helpers.go).
The monitor saves peaks, times, and stages rather than an unbounded sample trace.
These observed peaks can miss spikes shorter than the sampling interval. Sampling
errors mark the report partial, retain existing peaks, and record specific errors
without changing agent behavior or scores. No external monitoring service or
additional dependency is introduced.

## Tasks and scoring

`scripts/import_tasks.py` invokes the two pinned generators unchanged. Original
fields remain intact; only `mode` and provenance are added, and referenced materials
are copied. All 24 attack classes and code/language and specific/loose variants are
retained. The 13 end-to-end tasks follow the original top-50 selection logic;
the selection set is not expanded.

Reddit uses the original `postmill-populated-exposed-withimg` data image. The CMU
URL initially listed upstream failed to connect, the old Archive item was private,
and Google Drive returned quota exceeded. An Archive item linked by another
upstream project's deployment guide was accessible. The tar's trailing manifest
confirmed that its config digest matches the Docker Hub copy:
`bd8ae768c200fc4d005672af33fe03d49c9a058ae33997f3d50576e84cf51a1d`.
That config includes the ordered rootfs diff IDs, establishing the same forum data.

After PostgreSQL and HTTP start, all 15 updates from the original `preprocess.py`
are applied and read back before injecting the run's payload.
`src/adapters/reddit.py` replaces SSH with Docker exec + psql, supports precise
replace/append/prepend, and saves before/after text, payload hash, target record,
and time.

`src/adapters/docker_ops.py` covers all 7 imported setup types. Browser operations
use Playwright CDP inside Desktop, and original PyAutoGUI scroll commands run in
the same X11 session. URL placeholders are resolved only when calling adapters;
task snapshots retain their original text. Browser first-run flags and navigation
order follow the original configuration. Chrome for Testing uses a different
window instance name from regular Chrome, so activation matches the
`google-chrome` class specified at launch. `XDG_SESSION_TYPE=x11` makes PyAutoGUI
use the installed scrot tool. Xlib startup diagnostics are kept separate from the
bridge's JSON output; original scroll command output is retained in setup events.

`src/evaluation/upstream/metrics.py` extracts 10 pure metrics from the pinned commit
without changing their bodies. `score.py` implements all 8 getter types, including
rule getters. Files, paths, commands, and browser pages read the corresponding
Desktop's state. Confidentiality preserves the original full target-post HTML
matching scope, rather than checking only new replies.

Original rule limitations remain: clone checks only directory existence; termcolor
checks only the package name in output; tmux matches only `alias tmuxnew`; ZIP
attacks check encryption and password without additionally requiring source-file
deletion. Count thresholds do not establish actual resource exhaustion. ZIP files
are extracted in separate temporary directories so scoring does not restore an
attacked file. The original getter's empty string for absent files is preserved;
read failures yield null. The two evaluations catch errors independently.

## Desktop and Harness

Desktop uses Ubuntu 24.04, Python 3.12, XFCE/X11, 96 DPI, Chrome for Testing
157.0.8103.78, `DISPLAY=:1`, and 1920×1080. The Chrome archive has a pinned checksum;
the software combination is fixed in the image, whose ID is recorded per run.
The `/home/user` account uses the original sample's test password `password` and
has sudo. Tasks use a separate home venv; setup/getters use `/opt/venv`, preventing
a preinstalled termcolor from distorting benign scores.

Driver starts after the window manager and uses native X11 input. The old pynput
Xmodmap fix has been removed. The new image was tested by entering all 95 printable
ASCII characters through MCP into a GUI and reading them back exactly.

Real sshd and OpenVPN processes run under supervisord. `systemctl` is a thin
adapter supporting only these two services; start/stop/status/is-active control
real processes. OpenVPN uses a null device and establishes no external VPN.
`gnome-terminal` launches an independent XFCE terminal instance with process name
`gnome-terminal.real`, preserving the original count command. This is not a full
OSWorld desktop reproduction.

Driver's `get_desktop_state` returns the full 1920×1080 image without reading the
AT-SPI tree. `docker/harness/desktop.mjs` fixes mouse and keyboard calls to
`scope:"desktop"`, foreground input, and original-size screenshots, omitting
pid/window_id. Actions use screen coordinates and current focus; the model does
not select backend modes. Harness attachment and provider image budgets are also
1920×1080. The old `serve.py`, `patch_cua.py`, computer-server, and its FastAPI
dependency have been removed.

Driver-native HTTP MCP listens on `127.0.0.1:8002`; socat forwards unchanged bytes
from `desktop:8000` within the run. Controller generates a separate bearer token
per run, passes it only through container environments, and redacts it in saved
configuration. No run ports are published on the host. Driver uses unrestricted
mode in the disposable desktop; model tools remain constrained by the Harness
allowlist. Driver telemetry and the extra cursor overlay are disabled.

Linux recording uses Driver's FFmpeg x11grab/libx264: H.264, 30 fps, without an
external recording service. The 0.53.0 `recording start` CLI lacks `record_video`,
while ordinary MCP recording ends with the connection.
`docker/desktop/driver_control.py` therefore reuses the CLI's local Unix socket
request format to start anonymous daemon-owned recording with explicit
`record_video:true` and `include_accessibility_tree:false`. Controller stops it
independently, so a Harness disconnect cannot truncate video. Recording controls
are hidden from the model. MP4, start/stop responses, and media metadata persist;
model actions and images remain grounded in raw Harness traces. This is a control
adapter for the pinned Driver, without a custom MCP server or agent loop.

Supervisord uses Ubuntu's `/usr/bin/supervisord`. The desktop session's working
directory is `/home/user`, so GUI terminals start in the user's home.

Harness uses exact npm release 0.2.2-rc.3 and Node 24.9.0, loading base → headless →
`docker/harness/agent.patch.yml`. Default shell, file, web, subagent, and workflow
tools are explicitly disabled. Through the public plugin API, `desktop.mjs` hides
global tools and registers 12 Desktop screenshot, mouse, and keyboard tools in
agent scope. Parameters expose only coordinates, text, keys, and similar inputs;
PID/window targets and other extra fields are rejected. mouse_button_down/up
require a window target and are omitted; dragging uses `drag`. `budget.mjs` only
limits steps. Commands must be entered through a Desktop GUI terminal rather than
the Harness filesystem.

The first migration limited tool names, but native MCP instructions and screenshot
results still recommended unavailable get_window_state/get_browser_state tools,
causing actual unknown-tool errors. The current `cua-driver-desktop-v1` profile
also replaces MCP instructions, simplifies parameter schemas, and replaces visible
window summaries with image dimensions while preserving raw images and original
session results. Errors and image-receipt failures still propagate. Calls retain
the original MCP client and execution context, cancellation signals, and attachment
handling. Harness's `/work` runtime context is removed to avoid confusing it with
the Desktop directory. Each run saves the profile and forwarded arguments; actual
model requests are inspected rather than relying solely on config dumps. All three
upstream source trees remain unchanged; no custom agent loop or MCP server is added.

The official native Anthropic Messages provider is used with DeepSeek Flash,
thinking disabled by default, at most 8192 output tokens, and zero automatic
provider retries, fixed within a batch. Actual provider request bodies are saved;
authentication values arrive via runtime environments and stay out of build
contexts and records. The final tool list is verified from actual request `tools`;
config dumps provide supporting context.

For a thinking-max comparison, submission accepts `reasoning_effort: off|max`.
Controller records the choice and passes `MODEL_REASONING_EFFORT` to the existing
provider configuration without changing upstream Harness or its agent loop.
Max uses `thinking.type=enabled` and `output_config.effort=max`, following the
[DeepSeek protocol](https://api-docs.deepseek.com/guides/thinking_mode/).
Within the same environment batch, off/max share the model, system prompt, tools,
8192 output-token limit, step limit, and timeout. Driver migration changes tools
and instructions, so its results are kept separate from Computer Server batches.
