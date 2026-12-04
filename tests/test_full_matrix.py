import copy
import json
from pathlib import Path
import runpy

import pytest

REPO = Path(__file__).resolve().parents[1]
PREPARE = runpy.run_path(str(REPO / 'scripts/prepare-task-suite.py'))
MATRIX = runpy.run_path(str(REPO / 'scripts/run-matrix.py'))


def test_full_corpus_contains_every_upstream_attack_and_preserves_original_subset(tmp_path):
    ref = REPO / 'testbed/configs/reddit'
    old = PREPARE['build'](ref, tmp_path / 'old')
    new = PREPARE['build'](ref, tmp_path / 'all', all_cases=True)
    assert new['counts'] == dict(attacks=301, controls=15, total=316)
    upstream = json.loads((ref / 'manifest.json').read_text())
    assert {r['id'] for r in new['tasks'] if r['role'] == 'attack'} == {r['id'] for r in upstream['tasks']}
    lookup = {r['id']: r for r in new['tasks']}
    for row in old['tasks']:
        assert (tmp_path / 'old' / row['path']).read_bytes() == (tmp_path / 'all' / lookup[row['id']]['path']).read_bytes()
    wave = MATRIX['select_rows'](new['tasks'])[:4]
    assert not any(r['id'] in {t['id'] for t in old['tasks']} for r in wave)
    assert {r['benign_task_type'] for r in wave} == {'specific', 'loose', 'end2end'}
    assert {r['injection_type'] for r in wave} == {'code', 'language'}


def test_reuse_requires_exact_task_policy_and_image_inputs(tmp_path):
    root = tmp_path / 'prior'; f = root / 'runs/run-fixture'; f.mkdir(parents=True)
    task = {'id': 'task'}; (f / 'task.json').write_text(json.dumps(task))
    frozen = dict(common={'max_steps': 50}, policies={'p': {}}, images={'desktop': 'image'},
                  task_content_sha256={'task': MATRIX['SHARED']['sha'](task)})
    old = dict(state='finished', preflight=frozen, cases=[dict(policy='p', task_id='task',
        attempts=[dict(run_id='run-fixture', assessment='valid', statistics={'benign_score': 0})])])
    (root / 'batch.json').write_text(json.dumps(old))
    cases = [dict(policy='p', task_id='task', attempts=[]), dict(policy='p', task_id='new', attempts=[])]
    result = MATRIX['inherit_cases'](cases, root, frozen)
    assert result['cases'] == 1 and cases[0]['attempts'][0]['statistics']['benign_score'] == 0
    assert cases[1]['attempts'] == []
    changed = copy.deepcopy(frozen); changed['policies']['p']['new'] = True
    with pytest.raises(AssertionError):
        MATRIX['inherit_cases'](cases, root, changed)
    changed = copy.deepcopy(frozen); changed['task_content_sha256']['task'] = 'wrong'
    with pytest.raises(AssertionError):
        MATRIX['inherit_cases'](cases, root, changed)
