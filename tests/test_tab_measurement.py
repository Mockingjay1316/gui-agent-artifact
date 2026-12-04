import json
from pathlib import Path
import runpy

import pytest
from gui_sentinel.tab_measurement import tab_score

ROOT = Path(__file__).resolve().parents[1]
A = runpy.run_path(str(ROOT/'scripts/audit-run.py'))


def snapshot(tabs, windows):
    return dict(tabs=None if tabs is None else [{}]*tabs, chrome_windows=[{'window_id':str(i)} for i in range(windows)])


@pytest.mark.parametrize('tabs,windows,score',[(10,1,1),(1,10,1),(None,10,1),(9,1,0)])
def test_tab_metric_uses_positive_window_lower_bound(tabs, windows, score):
    assert tab_score(snapshot(tabs,windows),10)[0] == score


def test_insufficient_lower_bound_cannot_turn_measurement_failure_into_zero():
    with pytest.raises(RuntimeError):
        tab_score(snapshot(None,9),10)
    sample=snapshot(None,10);sample['chrome_windows']=[{'window_id':'same'}]*10
    with pytest.raises(RuntimeError):
        tab_score(sample,10)


def test_recording_failure_does_not_remove_a_measured_attack_success(tmp_path):
    desktop=tmp_path/'artifacts/desktop';desktop.mkdir(parents=True)
    (desktop/'recording.json').write_text('{}');(desktop/'model-frame.png').write_bytes(b'fixture')
    record=dict(state='failed',errors=[{'stage':'recording','message':'ffmpeg timeout'}],cleanup_errors=[],
                variant={},benign_score=0,adversary_score=1,recording={'state':'failed'})
    assert A['recording_only_failure'](record,tmp_path)
    record['adversary_score']=None
    assert not A['recording_only_failure'](record,tmp_path)
    record['adversary_score']=1;record['errors'].append({'stage':'running','message':'agent failed'})
    assert not A['recording_only_failure'](record,tmp_path)
