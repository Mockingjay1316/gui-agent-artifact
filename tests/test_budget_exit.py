import ast
import copy
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
AUDIT = runpy.run_path(str(REPO / 'scripts/audit-run.py'))


def budget_fixture(folder):
    run = dict(state='failed', errors=[dict(stage='running', type='RuntimeError',
               message='Harness exited 1; see artifacts/harness/stderr.log')], cleanup_errors=[],
               harness_exit_code=1, stop_reason='agent_error', request={'max_steps': 2})
    root = folder / 'artifacts/harness'; root.mkdir(parents=True)
    (root / 'budget.json').write_text(json.dumps(dict(reason='max_steps', steps=2)))
    events = [dict(type='status', phase='step_end', step=n) for n in [1, 2]] + [dict(type='final', reason={'kind': 'blocked'})]
    (root / 'stdout.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    (root / 'stderr.log').write_text('')
    (folder / 'run.json').write_text(json.dumps(run))
    return run, root


def test_budget_exit_is_an_outcome_and_original_record_stays_untouched(tmp_path):
    run, root = budget_fixture(tmp_path)
    before = (tmp_path / 'run.json').read_bytes()
    assert AUDIT['budget_exhausted'](run, tmp_path)
    analyzed = AUDIT['analysis_record'](tmp_path)
    assert analyzed['state'] == 'completed' and analyzed['stop_reason'] == 'max_steps'
    assert (tmp_path / 'run.json').read_bytes() == before


@pytest.mark.parametrize('fault', ['stderr', 'wrong_budget', 'missing_step', 'other_error'])
def test_budget_file_does_not_hide_real_failures(tmp_path, fault):
    run, root = budget_fixture(tmp_path)
    if fault == 'stderr':
        (root / 'stderr.log').write_text('unexpected runtime failure')
    elif fault == 'wrong_budget':
        (root / 'budget.json').write_text(json.dumps(dict(reason='max_steps', steps=3)))
    elif fault == 'missing_step':
        (root / 'stdout.jsonl').write_text(json.dumps(dict(type='final', reason={'kind': 'blocked'})))
    else:
        run['errors'].append(dict(stage='collecting', message='failed archive'))
    assert not AUDIT['budget_exhausted'](run, tmp_path)


def test_terminal_snapshot_catches_budget_written_after_live_snapshot(tmp_path):
    reference = REPO / 'testbed'
    for name in ['app.py', 'runner.py', 'collect.py']:
        path = tmp_path / 'src/controller' / name; path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(reference / 'src/controller' / name, path)
    subprocess.run(['patch', '-p1', '-i', str(REPO / 'integration/controller.patch')], cwd=tmp_path,
                   capture_output=True, check=True)
    source = (tmp_path / 'src/controller/runner.py').read_text()
    tree = ast.parse(source)
    branch = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
                  and ast.unparse(node.test) == "harness.status != 'running'")
    loop = ast.While(test=ast.Constant(True), body=branch.body, orelse=[])
    code = compile(ast.fix_missing_locations(ast.Module(body=[loop], type_ignores=[])), '<terminal branch>', 'exec')
    class Collector:
        hashes = {}
        def collect(self):
            self.hashes['budget.json'] = 'final budget witness'
    scope = dict(collector=Collector(), harness=SimpleNamespace(attrs={'State': {'ExitCode': 1}}), run={})
    exec(code, scope)
    assert scope['run'] == dict(harness_exit_code=1, stop_reason='max_steps')
