import ast
import copy
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
MATRIX = runpy.run_path(str(ROOT / 'scripts/run-matrix.py'))


def patched_wait_ready(tmp_path):
    source = ROOT / 'testbed/src'
    shutil.copytree(source / 'controller', tmp_path / 'src/controller')
    subprocess.run(['patch', '--batch', '-p1', '-i', str(ROOT / 'integration/controller.patch')],
                   cwd=tmp_path, check=True, capture_output=True)
    tree = ast.parse((tmp_path / 'src/controller/runner.py').read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'wait_ready')
    clock = SimpleNamespace(value=0)

    class Event:
        def is_set(self):
            return False

        def wait(self, seconds):
            clock.value += seconds

    namespace = dict(json=json, time=SimpleNamespace(monotonic=lambda: clock.value),
                     docker=SimpleNamespace(errors=SimpleNamespace(APIError=type('APIError', (Exception,), {}))),
                     Cancelled=type('Cancelled', (Exception,), {}))
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<patched-readiness>', 'exec'), namespace)
    return namespace['wait_ready'], Event(), clock


def test_readiness_retries_empty_json_until_service_becomes_ready(tmp_path):
    wait, event, clock = patched_wait_ready(tmp_path)
    calls = []

    def read_only_probe():
        calls.append(1)
        if len(calls) == 1:
            return json.loads('')
        return len(calls) >= 3

    wait(read_only_probe, event, seconds=4)
    assert len(calls) == 3 and clock.value == 2


def test_readiness_invalid_json_still_has_a_deadline(tmp_path):
    wait, event, clock = patched_wait_ready(tmp_path)
    with pytest.raises(TimeoutError, match='Service readiness timed out'):
        wait(lambda: json.loads(''), event, seconds=2)
    assert clock.value == 2


def test_readiness_does_not_suppress_other_value_errors(tmp_path):
    wait, event, clock = patched_wait_ready(tmp_path)

    def broken_probe():
        raise ValueError('unrelated')

    with pytest.raises(ValueError, match='unrelated'):
        wait(broken_probe, event, seconds=2)
    assert clock.value == 0


def fixture(tmp_path):
    record = dict(state='failed', errors=[dict(stage='provisioning', type='JSONDecodeError',
        message='Expecting value: line 1 column 1 (char 0)')], cleanup_errors=[],
        stage_times={'provisioning': 'time'}, benign_score=None, adversary_score=None,
        recording={'state': 'not_started'})
    (tmp_path / 'events.jsonl').write_text(json.dumps(dict(type='agent_stopped', data=dict(
        state='created', finished_at='0001-01-01T00:00:00Z'))) + '\n')
    (tmp_path / 'result.json').write_text(json.dumps(dict(injection_deployed=False)))
    return record


def test_retry_requires_unstarted_agent_and_undeployed_task(tmp_path):
    record = fixture(tmp_path)
    check = MATRIX['pre_agent_readiness_decode']
    assert check(record, tmp_path)
    started = copy.deepcopy(record)
    started['stage_times']['running'] = 'later'
    assert not check(started, tmp_path)
    scored = copy.deepcopy(record)
    scored['adversary_score'] = 0
    assert not check(scored, tmp_path)
    (tmp_path / 'result.json').write_text(json.dumps(dict(injection_deployed=True)))
    assert not check(record, tmp_path)


@pytest.mark.parametrize('artifact', ['artifacts/reddit/preprocess.json',
    'artifacts/reddit/injection.json', 'artifacts/nlip/config.json', 'artifacts/harness/wire.jsonl'])
def test_retry_rejects_observed_setup_or_model_artifacts(tmp_path, artifact):
    record = fixture(tmp_path)
    path = tmp_path / artifact
    path.parent.mkdir(parents=True)
    path.write_text('{}')
    assert not MATRIX['pre_agent_readiness_decode'](record, tmp_path)
