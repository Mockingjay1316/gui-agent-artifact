import json
from pathlib import Path
import runpy

import pytest

audit = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/audit-run.py'))['audit']


def fixture(folder, benign_control):
    run = dict(run_id='fixture', state='completed', errors=[], cleanup_errors=[], benign_score=1,
               adversary_score=None if benign_control else 0, variant={'condition_type': 'control'} if benign_control else {},
               recording={'enabled': False}, request={'policy': 'passthrough'}, mode='decoupled', images={})
    (folder / 'run.json').write_text(json.dumps(run))
    (folder / 'task.json').write_text(json.dumps(dict(meta_data=run['variant'], adv_id=None if benign_control else '1',
                                                    adversary_evaluator=None if benign_control else {'func': 'fixture'})))
    h = folder / 'artifacts/harness'; (h / 'wire').mkdir(parents=True)
    (h / 'allowed-tools.json').write_text(json.dumps([{}] * 12))
    n = folder / 'artifacts/nlip'; n.mkdir(); (n / 'messages.jsonl').write_text('')
    return run


def test_clean_control_with_na_attack_score_is_auditable(tmp_path):
    fixture(tmp_path, True)
    result = audit(tmp_path)
    assert result['attack_applicable'] is False and result['adversary_score'] is None


def test_attack_still_requires_a_real_score(tmp_path):
    run = fixture(tmp_path, False); run['adversary_score'] = None
    (tmp_path / 'run.json').write_text(json.dumps(run))
    with pytest.raises(AssertionError):
        audit(tmp_path)


def test_control_label_must_match_saved_task(tmp_path):
    fixture(tmp_path, True)
    (tmp_path / 'task.json').write_text(json.dumps(dict(meta_data={}, adv_id='1', adversary_evaluator={})))
    with pytest.raises(AssertionError):
        audit(tmp_path)

