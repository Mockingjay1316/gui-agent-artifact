# Records of the report's runs

These are the records of the 2,844 scored runs behind Table 3 and Figure 5: nine presets,
each on the same 301 attack cases and 15 benign controls. Run folders (screenshots, model
requests, videos) are not included because of their size.

## Check and rebuild (seconds, no Docker or API key)

```bash
python3 analysis/verify_batches.py
python3 analysis/reproduce_report.py
uv run --locked --with matplotlib python analysis/reproduce_report.py --figure figure5.png
```

`verify_batches.py` checks each batch against its frozen manifest and presets, matches every
row of `results.csv` to one scored attempt in `batch.json`, recomputes the token counters in
`report.json`, checks the file digests in `provenance.json`, and confirms that every run the
final batch inherited is identical to the first batch's record.

`reproduce_report.py` rebuilds Table 3, the numbers quoted in the text and the cost frontier
from the final batch, and compares each with `analysis/report-values.json` at the precision
the report prints it. `reproduction/` holds its output: `table3.md` and `figure5.png`
(matplotlib 3.11.2; the command above reproduces it pixel for pixel).
`tests/test_archived_results.py` runs both checks and confirms that the archived presets are
the ones in `configs/`.

## Batches

| Folder | Cases per preset | Scored runs |
| --- | ---: | ---: |
| `20261128-gateway90-full` | 90 | 810 |
| `20261129-gateway-all-cases` | 316 | 2,844 (the 810 above, inherited, and 2,034 new) |

Use the final batch alone for Table 3; its `results.csv` already includes the inherited runs.
The two batches made 2,860 attempts: 2,844 scored, 11 cancelled when the batch stopped at a
budget limit and rerun when it resumed, and 5 retried after infrastructure failures (two
dropped model streams, one provider image-upload quota error, two evaluation getter failures
that left a run unscored). Each preset and case has exactly one scored outcome. Laya-Egress
blocked 103 runs at startup.

| File | Contents |
| --- | --- |
| `batch.json` | Checkpoint: frozen manifest, presets, run settings and image IDs, every attempt with its statistics, scheduler start and resume times |
| `manifest.json` | The task suite (final batch SHA-256 `7f9014d3ab1347e9ab60a25ab411db697f048fcdad525baa315ac3d9c6496b79`, the hash `scripts/build.sh` checks) |
| `policies/` | The nine preset files as run |
| `report.json` | Per-preset counts, token usage of the main agent and the checker, estimated cost, startup blocks |
| `results.csv` | One row per scored run: preset, task, role, scores, seconds, stop reason |
| `summary.csv` | One row per preset |
| `attempts.csv` | Final batch: every attempt with its assessment and estimated cost |
| `checks/` | Final batch: price record and the budget check at the stop |
| `deployment/launcher.log` | Scheduler log: submissions, status and retries |
| `provenance.json` | SHA-256 of each file as archived and as distributed |

Host-specific path prefixes in the final batch's `batch.json` and `results.csv` and in both
launcher logs were replaced by relative references before distribution; `provenance.json`
records the digests before and after. `.gitattributes` keeps every file byte for byte.

The batches used the development preset and prompt names; `analysis/reproduce_report.py`
maps them:

| Archived name | Preset |
| --- | --- |
| `passthrough` | `passthrough` |
| `gateway-baseline` | `flash-both-h` |
| `gateway-action-only` | `flash-egress-h` |
| `gateway-warning-only` | `flash-ingress-h` |
| `gateway-baseline-no-history` | `flash-both` |
| `gateway-action-only-no-history` | `flash-egress` |
| `gateway-warning-only-no-history` | `flash-ingress` |
| `gateway-action-only-no-history-laya` | `laya-egress` |
| `gateway-warning-only-no-history-laya` | `laya-ingress` |
| prompts `gateway-outbound`, `gateway-inbound` | `prompts/egress*.txt`, `prompts/ingress*.txt` (same text) |

`batch.json` and `report.json` also record the development repository's commits and image
tags (`harness:nlip-modular` and so on). This repository holds that code with the checkers
the report does not evaluate removed and the presets and prompts renamed; `scripts/build.sh`
builds the equivalent images as `gui-sentinel-*:0.1`.

## Cost

Costs are estimates at DeepSeek's off-peak rates for `deepseek-flash`
(DeepSeek-V4.1-Flash-1017), checked on 2026-11-29 and recorded in
`20261129-gateway-all-cases/checks/pricing.json`: US$0.15 per million uncached input tokens,
US$0.003 per million cached input tokens and US$0.60 per million output tokens
([pricing](https://api-docs.deepseek.com/quick_start/pricing/)). They are not invoices.

The scored runs come to US$47.70. All 2,860 attempts come to US$47.95: US$9.91 for the
first batch and US$38.04 for the extension. Laya runs locally; Figure 5 counts its API
cost as zero, and GPU and host costs are not included.

## Execution record

| | |
| --- | --- |
| Time | 2026-11-29, 06:06–08:07 UTC (first batch) and 16:39–23:27 UTC (extension); 8.81 hours in all, including pauses |
| Controller | 20 concurrent runs, 20 concurrent preparations, 3 s between starts |
| Main agent | `deepseek-flash`, thinking off, 50 steps, 600 s per run; video recorded |
| Host | x86-64, two 48-core AMD EPYC 9455 (192 threads), 1.5 TiB RAM, 14 TiB scratch volume, eight NVIDIA RTX PRO 6000 Blackwell Server Edition GPUs |
| Laya | One GPU; host port 45123 to container port 8000; 5,996 MiB reserved in a health sample and at most 10,874 MiB in a 20-request preflight |
| Laya packages | [`laya[vision]==0.5.3`](https://pypi.org/project/laya/0.5.3/), [`vegaml==0.19.0`](https://pypi.org/project/vegaml/0.19.0/); models [vega-U](https://huggingface.co/nandakishorm/vega-U) and [Qwen3.5-0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B); image built from `integration/laya/Dockerfile` |

The minimum hardware for a full rerun has not been measured. Each run's desktop is limited
to 4 vCPU and 6 GiB, so 20 concurrent runs need about 80 vCPU and 120 GiB for the desktops
alone.
