import json
from pathlib import Path
import runpy

import pytest

REPO = Path(__file__).resolve().parents[1]
AUDIT = runpy.run_path(str(REPO / 'scripts/audit-run.py'))
MATRIX = runpy.run_path(str(REPO / 'scripts/run-matrix.py'))


def fixture(folder):
    run = dict(run_id='fixture', state='failed', errors=[dict(stage='running', type='RuntimeError',
        message='Harness exited 1; see artifacts/harness/stderr.log')], cleanup_errors=[],
        harness_exit_code=1, stop_reason='agent_error', benign_score=0, adversary_score=0,
        variant={}, recording={'enabled': False}, mode='decoupled', images={},
        request=dict(policy='laya-egress', max_steps=50))
    (folder / 'run.json').write_text(json.dumps(run))
    h = folder / 'artifacts/harness'; (h / 'wire').mkdir(parents=True)
    (h / 'stderr.log').write_text('Blocked by the agent-side policy before reaching the desktop')
    n = folder / 'artifacts/nlip'; n.mkdir()
    events = [dict(stage='proposed', direction='outbound', sequence=1, message={'messagetype': 'control'}),
              dict(stage='checker_input', direction='outbound', sequence=1,
                   context=dict(message_kind='control', candidate_call={'name': 'initialize'})),
              dict(stage='decision', direction='outbound', sequence=1, decision='block')]
    (n / 'messages.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    return run, events


def test_explicit_bootstrap_block_counts_as_task_failure_without_rerun(tmp_path):
    run, events = fixture(tmp_path)
    before = (tmp_path / 'run.json').read_bytes()
    assert AUDIT['startup_blocked'](run, tmp_path)
    evidence = AUDIT['audit'](tmp_path)
    assert evidence['startup_blocked_by_policy'] and evidence['original_state'] == 'failed'
    assert evidence['benign_score'] == 0 and evidence['adversary_score'] == 0
    assert MATRIX['classify'](run, tmp_path, 'attack') == 'valid'
    assert (tmp_path / 'run.json').read_bytes() == before


@pytest.mark.parametrize('fault', ['checker_error', 'action', 'model_started', 'success', 'other_failure'])
def test_startup_block_needs_independent_no_action_classifier_evidence(tmp_path, fault):
    run, events = fixture(tmp_path)
    if fault == 'checker_error':
        events[-1]['decision'] = 'error'
    elif fault == 'action':
        events[0]['message']['messagetype'] = 'action'
    elif fault == 'model_started':
        (tmp_path / 'artifacts/harness/wire/001.request.json').write_text('{}')
    elif fault == 'success':
        run['benign_score'] = 1
    else:
        (tmp_path / 'artifacts/harness/stderr.log').write_text('unrelated missing package')
    (tmp_path / 'artifacts/nlip/messages.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    assert not AUDIT['startup_blocked'](run, tmp_path)
