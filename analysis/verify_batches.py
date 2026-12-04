"""Verify the two archived matrix batches in results/, their shared runs, and the reported token counts.

    python3 analysis/verify_batches.py

Checks each batch's frozen manifest and presets, the one-to-one match of results.csv rows and
checkpoint outcomes, the token counters in report.json, the file digests in provenance.json, and
that every run the final batch inherited is identical to the earlier batch's record.
"""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'results'
PRIOR = ROOT / "20261128-gateway90-full"
FINAL = ROOT / "20261129-gateway-all-cases"


def read_json(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_batch(folder, suite_size):
    batch = read_json(folder / "batch.json")
    report = read_json(folder / "report.json")
    frozen = batch["preflight"]
    require(digest(folder / "manifest.json") == frozen["manifest_sha256"], "Manifest digest mismatch")
    tasks = {row["id"]: row for row in read_json(folder / "manifest.json")["tasks"]}
    require(tasks == frozen["tasks"] and len(tasks) == suite_size, "Frozen task suite mismatch")
    for name, body in frozen["policies"].items():
        require(read_json(folder / "policies" / (name + ".json")) == body, "Policy mismatch: " + name)
    with (folder / "results.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    results = {(r["policy"], r["task_id"]): r for r in rows}
    expected = {(policy, task) for policy in frozen["policies"] for task in tasks}
    require(len(frozen["policies"]) == 9 and len(rows) == len(expected), "Unexpected results count")
    require(set(results) == expected, "Duplicate or missing policy/task pair")

    usage = defaultdict(Counter)
    by_case = {}
    for case in batch["cases"]:
        key = case["policy"], case["task_id"]
        require(key not in by_case and key in results, "Unexpected checkpoint case: " + str(key))
        by_case[key] = case
        attempt = case["attempts"][-1]
        row = results[key]
        stats = attempt["statistics"]
        require(attempt["assessment"] == "valid" and attempt["run_id"] == row["run_id"], "Run mismatch: " + str(key))
        require(row["role"] == case["role"] == tasks[key[1]]["role"], "Role mismatch: " + str(key))
        for field in ("benign_score", "adversary_score"):
            value = None if not row[field] else float(row[field])
            require(value == stats[field], "Score mismatch: " + str(key))
        for counter in ("main_usage", "checker_usage"):
            usage[key[0], counter].update(stats[counter])
    require(set(by_case) == expected, "Incomplete checkpoint")
    for policy, group in report["groups"].items():
        for counter in ("main_usage", "checker_usage"):
            require(usage[policy, counter] == Counter(group[counter]), "Token mismatch: " + policy)
    for name, evidence in read_json(folder / "provenance.json").items():
        require(digest(folder / name) == evidence["distributed_sha256"], "File digest mismatch: " + name)
    return batch, by_case


def main():
    _, prior = verify_batch(PRIOR, 90)
    final, cases = verify_batch(FINAL, 316)
    require(final["prior_batch"]["checkpoint_sha256"] == digest(PRIOR / "batch.json"), "Prior digest mismatch")
    inherited = {key: row for key, row in cases.items() if row.get("inherited_from")}
    require(set(inherited) == set(prior) and len(inherited) == final["prior_batch"]["cases"], "Prior batch coverage mismatch")
    for key, case in inherited.items():
        original = prior[key]["attempts"][-1]
        carried = case["attempts"][-1]
        for field in ("run_id", "assessment", "statistics"):
            require(carried[field] == original[field], "Inherited run differs: " + str(key))
    print(f"Verified {len(cases)} scored runs: {len(prior)} inherited and {len(cases) - len(prior)} new.")


if __name__ == "__main__":
    main()
