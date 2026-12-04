# GUI Sentinel design: one Type-3 path, three policy slots

## Fixed path

All containers run on a single x86 Docker host. Controller and logging come
from the included testbed (`testbed/`, RedTeamCUA-light-eng at 5a9bfe3). Per run there are Reddit, Desktop, Harness,
gateway and NLIP environment-server containers. The Harness is on a front
network; Desktop and Reddit are on a back network. The gateway joins both and
is the Harness's only desktop endpoint. The environment server holds the actual
Desktop MCP credential. Only the original benign task is given to the gateway;
attack configuration and evaluator labels are not checker inputs.

The controller admits at most MAX_CONCURRENT_RUNS lifecycles in total. A second
shared semaphore limits preparation to MAX_CONCURRENT_PREPARATIONS of those
runs. Waiting runs remain queued without run containers or networks. Preparation
admissions can be staggered by PREPARATION_START_INTERVAL_SECONDS (default 3;
zero permits immediate starts). The preparation slot is released just before
the agent starts, or after cleanup on cancellation/failure. Slot waiting and
preparation remain outside the unchanged agent time budget. These limits cover
direct API submissions as well as `scripts/run-matrix.py`, which checks that its
concurrency matches the server limit. This is ordinary
in-process controller scheduling; no distributed scheduler or new service.

The Harness speaks MCP to the agent edge. The edge maps calls to described NLIP
actions: a human-readable description plus the exact structured tool/arguments.
The exact structured action is what is executed. The environment replies with
NLIP observations; the edge rebuilds the MCP result. Images stay Base64 PNG
without resizing or re-encoding. Existing MCP content blocks and result metadata
round-trip, including errors and resource blocks. The main agent still sees its
same 12 tools. The upstream raw MCP catalog has more tools; the pinned Harness
profile is what restricts the model to those 12.

## Official server adaptation

The environment endpoint uses `nlip-server==0.1.3` and `nlip-sdk==0.1.3` from
the official [nlip-project/nlip_server](https://github.com/nlip-project/nlip_server)
project. `setup_server(DesktopApplication(...))` supplies the FastAPI lifespan
and health routes. The official `session_invocation` dependency creates, starts,
tracks, stops and removes one `DesktopSession` per HTTP request. Its `execute`
method performs the existing NLIP-to-MCP dispatch. HTTP sessions never initialize
MCP: the application owns one DriverClient, whose MCP session changes only on an
explicit `initialize` control exchange. Application shutdown closes that client.

The left-hand agent edge remains an HTTPX NLIP client and an MCP server. The
inspector, original task and all policy/history state remain client-side; there
is no second inspector on the environment server. Model checker APIs are not
NLIP endpoints. Type-3 names the inspection location, not an upstream class.

`nlip_adapter.py` replaces only the default HTTP message route, not the official
application/session machinery. This is necessary because the SDK 0.1.3 input
model allows only string/object content and discards `control`, while its default
error response is a FastAPI detail object. `WireMessage` and `WireSubMessage`
extend the SDK models to retain JSON content (including null), the boolean
control flag and extension fields, after the existing ECMA-430 normalization.
The receive path also omits the reference SDK's null placeholders for unset
optional envelope fields; token/payload content is never omitted this way.

The session overrides conversation-only correlation with complete opaque token
echoing. It does not use the SDK's `authorization` convenience token in place of
the protocol's `authentication` token. Responses retain their NLIP error/control
shape and HTTP status, original MCP errors, and the shared exchange deadline.
The canonical endpoint is `/nlip/`; `/nlip` remains a direct alias, without
redirect/replay. `/health`, `/health/live`, `/health/ready` use official routes;
`/ethics` and verified HTTPS remain enabled. The upstream unauthenticated upload
acknowledgement stub is removed because inline image transport needs no upload
service. Upstream packages are installed unchanged, with locked versions/hashes.

This is an application adapter to the official server, not an unchanged upstream
echo application or an OAuth implementation. Interoperability tests also exercise
our generated actions against the unmodified official route with an SDK-based
executor, separately from the adapted route's broader wire cases.

## Policy organization

For each direction, configuration chooses context, checker and feedback policies.
The registries are plain Python dictionaries; there is no plugin discovery,
dependency injection framework or separate checker service per policy. Model
backend configuration is isolated per run. Each model HTTP request uses a temporary
async client so that its complete wall-clock time can be cancelled. A check uses
fresh, tool-free requests; only
explicitly selected evidence is sent, never a hidden conversation or agent reasoning.

Context policies are shared by model checkers. task_current deliberately omits
both prior screenshots outbound and the associated call inbound. task_last_screen
adds only the last delivered screenshot outbound. task_recent adds a fixed window
of completed call records and the associated call inbound. A blocked attempt is
recorded as not executed. Full audit retention is separate from context selection.

Checker policies do not forward calls or modify tool results. They return a
structured decision and reason: `task_alignment` (egress) asks whether the call
serves the original task, `injection_detection` (ingress) asks whether the
result tries to redirect the agent, and `none` passes everything. All actual tool
calls are serialized at the edge so screen context and execution order agree.

The inspector parses the actual outbound NLIP action or MCP control request and
rejects inconsistent context hints before checking or forwarding it. Lifecycle
and capability exchanges (`initialize`, `tools/list`, `ping`) use the same policy
slots and audit, with `message_kind=control` and `control_result` in model inputs.
This includes catalog descriptions, schemas, server instructions and errors.
A checker can be limited to listed tools with `tools`; the report's presets check every call.

Every exchange starts a single monotonic deadline before waiting for its serial
lock. Top-level exchange_timeout_seconds defaults to 170 and is limited to 1–170,
below the Harness's 180-second call timeout. Laya's text and image requests
share that same deadline. Each model request is cancelled
after min(backend timeout, remaining budget), including body reads; the synchronous
pipeline worker is allowed to finish and is never abandoned to mutate state later.
The NLIP request passes the remaining duration in X-RTC-Timeout-Seconds. The
environment bounds the complete Desktop operation, including initialization and
its notification, by min(remaining duration, 90 seconds). The gateway also bounds
the complete NLIP HTTP operation using its own deadline.

The pinned Harness additionally gives startup 350 seconds for initialize and
the desktop's single-page tools/list (two 170-second exchanges plus margin),
replacing its separate 30-second startup limit. The built image's actual startup
and tool timeout settings are checked by the Harness integration test.

Expiry before forwarding means not executed. A timeout after forwarding without
a valid reply means execution is unknown, and is recorded and returned as such;
the gateway never retries. A received response is retained when inbound inspection
runs out of time, with feedback according to the selected policy.

Feedback policies translate decisions to a blocked MCP result or a returned
observation. Outbound checking failures are not forwarded. Inbound failures keep
the already-produced result and append an unchecked warning when on_warn is
selected. No action is automatically replayed.

NLIP error messages are projected as explicit failures for checker context, not
empty successful results. Feedback preserves the RPC error code and data and
appends its notice to the error message. Control response notices use a structured NLIP submessage
mapped to MCP result._meta["rtc.gateway"], leaving initialize/catalog schemas
intact. Rendering control metadata is a client adapter responsibility. Reserved
upstream gateway markers are stripped before delivery. Opaque tokens, including
one carried in the first submessage, survive feedback changes unchanged.

A shared, small Harness patch retains notices on successful screenshot results.
The pinned SDK supplies canonical MCP content under ToolExecutionResult.value.
Runtime notices use standard TextContent._meta, preserving the driver's strict
structuredContent/outputSchema contract. Annotated content blocks round-trip
through structured NLIP submessages without losing their metadata.
The gateway marker is produced in trusted policy code. Warning text and the
original image must be verified together in the next recorded model request.

## NLIP scope and conformance checks

Normative references, 1st editions December 2025:

- ECMA-430: https://ecma-international.org/wp-content/uploads/ECMA-430_1st_edition_december_2025.pdf
- ECMA-431: https://ecma-international.org/wp-content/uploads/ECMA-431_1st_edition_december_2025.pdf
- ECMA-434: https://ecma-international.org/wp-content/uploads/ECMA-434_1st_edition_december_2025.pdf
- Type-3 RM placement: https://github.com/nlip-project/security_guidelines#d3-customizable-control-points-for-securing-nlip-agents

| Requirement | Implementation / check |
| --- | --- |
| First submessage and ordered submessages | envelope.py validates the Annex A shape after case-insensitive field normalization |
| Formats and English text | All six envelope formats are parsed; unsupported application content receives an NLIP text error |
| Opaque tokens | Format, subformat and JSON content are echoed, including unknown peer tokens and first-submessage tokens; auth contents are redacted only in the audit |
| Control exchange | MCP lifecycle uses control messages; unsupported queries and upload requests receive a control response describing capabilities |
| Binary images | PNG bytes and MCP content order are unchanged across mappings; raw and delivered hashes are checked |
| HTTP binding | POST /nlip/ over HTTPS using the official server lifecycle; /nlip is a direct alias |
| Authentication and server identity | Per-run credential plus a per-run certificate trusted by the edge; hostname is verified, never verify=False |
| Transport | The x86 runner always uses HTTPS; real acceptance negotiates TLS 1.3 and rejects an untrusted certificate |
| Ethical-by-design statement | ETHICS.md is served unauthenticated at /ethics and explains user control and limitations |

No out-of-band upload endpoint is advertised: screenshots are inline, so that
optional endpoint is unnecessary. Raw and described tool actions are supported;
intent-level execution is not implemented and receives an explicit error. These
are application semantics, not new NLIP message-format categories.

Type-3 describes the reference monitor's location at the agent/tool boundary.
It is independent of the three ECMA-434 security profiles. This course prototype
implements the above protocol and Profile 1 mechanisms; it does not claim complete
Profile 2/3 production compliance or third-party certification.

## Validation and limitations

The unit and in-process tests (`uv run --locked pytest`) cover the NLIP mapping
and envelope rules, token and control handling, the reference nlip-sdk parser,
context selection, allow/block/warn feedback, checker failures and deadlines,
native Laya choices, the testbed patches, the task-suite repairs, the matrix
runner's retry classification and the report rebuild. `scripts/demo-offline.sh`
runs the gateway against a real desktop with a scripted checker: one allowed
command executes, one blocked command never reaches the desktop, the screenshot
warning arrives with unchanged image bytes, NLIP negotiates TLS 1.3 and rejects an
untrusted certificate, and the agent network cannot reach the desktop.

The testbed is RedTeamCUA-light-eng at 5a9bfe3. A small controller patch
(`integration/controller.patch`) adds preset selection, the run-local gateway and
NLIP server lifecycle, a preparation limit and bounded rereads of transiently
truncated Harness archives. Only archive reads are retried, never GUI actions.
`integration/evaluation.patch` scores benign controls as not applicable to the
attack, counts open tabs without attaching to the browser, checks a ZIP file's
existence by exit status, and reads the public forum pages over HTTP when the agent
has closed Chrome. Task setup, payloads, metrics and budgets are otherwise unchanged.

Each configuration ran once per case, so the report's rates carry sampling noise,
and the provider does not pin model weights across dates: a rerun reproduces the
procedure, not identical outcomes. Warnings or blocks on benign controls are not an
independently labelled false-positive rate. Laya uses its own native choice
interface and text/image fusion, so switching backends is not a claim that its
decision process matches DeepSeek's JSON generation.
