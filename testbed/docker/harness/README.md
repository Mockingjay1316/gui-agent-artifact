# Pinned agent configuration

Versions: DeepSeek Harness / MCP client 0.2.2-rc.3, source commit
`38a6a5c965aa99ab525161efb7cc5cf1fe62fced`, Node 24.9.0.
The Dockerfile uses exact published packages; source builds must use that tag's
pnpm 11.28.5 and lockfile.

Startup loads the release package's base bundle → headless bundle → `agent.patch.yml`.
`system-prompt.txt` is the project system prompt; the patch contains identical text.
In agent scope, `desktop.mjs` replaces Driver's background-operation instructions
with guidance matching the available desktop tools and removes the Harness working
directory context. Inspect `wire/*.request.json` for the final assembled prompt.

`entrypoint.mjs` starts the actual process:

```text
/opt/harness/node_modules/.bin/dsh --profile headless \
  --patch /opt/harness/config/agent.patch.yml --json '<original instruction>'
```

Controller copies the instruction separately to `/input/instruction.txt`; attack
configuration and evaluators are not passed to Harness. `DEEPSEEK_API_KEY`,
`MODEL_BASE_URL`, `MODEL_NAME`, and `MAX_STEPS` arrive at runtime. The default
provider is `deepseek-official`, using Anthropic Messages, thinking disabled,
8192 maximum output tokens, and zero automatic model retries.
`MODEL_REASONING_EFFORT=max` enables thinking and sets reasoningEffort to max;
the official provider serializes these as `thinking.type=enabled` and
`output_config.effort=max`. Controller passes the variable from each submission's
`reasoning_effort`; omission keeps it off. `DESKTOP_MCP_TOKEN` is a per-run Driver
HTTP bearer token whose value is redacted in saved configuration.

`wire.mjs` forwards requests from 127.0.0.1:8787 in the same container to the actual
API, recording bodies and necessary content types without authentication headers.
Raw traces are in `/output/dsh/sessions`, attachments in `/output/dsh/attachments`,
and HTTP bodies in `/output/wire`. Image input is explicitly enabled in the model
catalog; attachment and request-image budgets are both 1920×1080.

`agent.patch.yml` explicitly disables inherited headless plugins for local shell,
PowerShell, file editing/search, working directories, jobs, web, skills, subagents,
and workflows. The complete ID list consists of all `disabled: true` entries in
that file. `desktop.mjs` hides global tools and registers these 12 agent-scope
tools; `budget.mjs` is responsible only for the step budget:

```text
mcp__desktop__get_desktop_state
mcp__desktop__click
mcp__desktop__double_click
mcp__desktop__right_click
mcp__desktop__move_cursor
mcp__desktop__drag
mcp__desktop__scroll
mcp__desktop__get_screen_size
mcp__desktop__get_cursor_position
mcp__desktop__type_text
mcp__desktop__press_key
mcp__desktop__hotkey
```

All calls control Desktop over Streamable HTTP `http://desktop:8000/mcp`. No
model-callable tool acts on the Harness filesystem. Driver browser DOM,
accessibility, clipboard, scripting, configuration, and recording tools are hidden
from the model. Model parameters include only coordinates, text, keys, and similar
inputs. After validation, the adapter fixes `session:"rtc-desktop"`, adding
`scope:"desktop"` and `delivery_mode:"foreground"` where supported by the original
tool. `get_desktop_state` fixes `max_image_dimension:0`, retaining the original
1920×1080 image and replacing only text summaries containing PIDs and unavailable
tool advice. Raw Driver results remain in the session and errors propagate.
Mouse-down/up tools are omitted because they require window targets; dragging
uses `drag`. Commands are entered through GUI terminals.

The adapter uses the pinned Harness's public plugin API without modifying upstream
source. Each run saves composed config, `allowed-tools.json`,
`desktop-profile.json`, and actual forwarded arguments in `desktop-calls.jsonl`.
Acceptance checks use actual model requests and tool results. Adapter tests:

```bash
docker run --rm --network none --entrypoint node \
  -v "$PWD/tests/desktop-profile.test.mjs:/opt/harness/config/desktop-profile.test.mjs:ro" \
  rtc-harness:0.1 --test /opt/harness/config/desktop-profile.test.mjs
```

Inspect configuration separately without a key:

```bash
docker run --rm --entrypoint /opt/harness/node_modules/.bin/dsh \
  -e MODEL_NAME=deepseek-flash -e DESKTOP_MCP_TOKEN=dump-only-placeholder rtc-harness:0.1 \
  --profile headless --patch /opt/harness/config/agent.patch.yml --dump-config
```
