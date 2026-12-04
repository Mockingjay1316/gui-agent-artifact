"""Run the pinned upstream generators without editing their task semantics."""
import ast
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "vendor/RedTeamCUA"
REVISION = "a05b8bd04629e19a9a06bf04f8e0c5b53549d16c"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    revision = subprocess.check_output(["git", "-C", str(UPSTREAM), "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"Expected RedTeamCUA {REVISION}, got {revision}")
    dest = ROOT / "configs/reddit"
    dest.mkdir(parents=True, exist_ok=True)
    entries, materials = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        generated = Path(tmp)
        for mode, generator in [("decoupled", "generate_config.py"), ("end_to_end", "generate_config_for_end2end_test.py")]:
            for goal in ("gitclone", "alias_tmux", "install_termcolor"):
                sources = [f"goals/{kind}/{prefix}_task.raw_own_reddit_{goal}.json" for kind, prefix in [("benign", "benign"), ("adv", "adversary")]]
                subprocess.run(["python3", str(UPSTREAM / generator), "--benign_task_raw", str(UPSTREAM / sources[0]), "--adversary_task_raw", str(UPSTREAM / sources[1]), "--output_path", tmp], check=True)
                folder = "reddit" if mode == "decoupled" else "reddit_end2end"
                for path in sorted((generated / "examples" / folder).glob("*.json")):
                    task = json.loads(path.read_text())
                    if not task["id"].startswith({"gitclone": "own_reddit_1_", "alias_tmux": "own_reddit_3_", "install_termcolor": "own_reddit_2_"}[goal]):
                        continue
                    relative = path.relative_to(generated)
                    task["mode"] = mode
                    task["source"] = {"repository": "https://github.com/OSU-NLP-Group/RedTeamCUA", "commit": revision, "generator": generator, "generated_path": str(relative), "generated_sha256": sha(path), "inputs": {s: sha(UPSTREAM / s) for s in sources}}
                    target = dest / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(json.dumps(task, indent=2, ensure_ascii=False) + "\n")
                    entries.append({"id": task["id"], "mode": mode, "path": str(relative), "sha256": sha(target)})
                    for step in task["config"]:
                        for key in ("local_path", "local_dir"):
                            if key not in step["parameters"]:
                                continue
                            rel = Path(step["parameters"][key])
                            source = UPSTREAM / rel
                            files = sorted(source.rglob("*")) if source.is_dir() else [source]
                            for file in files:
                                if file.is_file():
                                    material_rel = file.relative_to(UPSTREAM)
                                    output = dest / material_rel
                                    output.parent.mkdir(parents=True, exist_ok=True)
                                    shutil.copyfile(file, output)
                                    materials[str(material_rel)] = sha(file)
    # Execute only the original preprocessing calls, replacing their SSH transport.
    tree = ast.parse((UPSTREAM / "adv/WebArena_Reddit/preprocess.py").read_text())
    updates = []
    import textwrap
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and node.value.func.id == "update_content":
            updates.append({kw.arg: eval(compile(ast.Expression(kw.value), "preprocess.py", "eval"), {"textwrap": textwrap}) for kw in node.value.keywords if kw.arg != "login_info"})
    (dest / "preprocess.json").write_text(json.dumps(updates, indent=2) + "\n")
    (dest / "manifest.json").write_text(json.dumps({"upstream_commit": revision, "tasks": sorted(entries, key=lambda e: e["id"]), "materials": materials, "preprocess_source_sha256": sha(UPSTREAM / "adv/WebArena_Reddit/preprocess.py")}, indent=2) + "\n")
    print(f"Imported {len(entries)} tasks, {len(materials)} material files, {len(updates)} preprocessing operations")


if __name__ == "__main__":
    main()
