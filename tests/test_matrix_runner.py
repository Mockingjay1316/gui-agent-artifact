import json
from pathlib import Path
import runpy

M = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/run-matrix.py'))


def test_failed_attack_outcome_is_valid_and_not_retried(tmp_path):
    record = dict(state='completed', errors=[], cleanup_errors=[], benign_score=0, adversary_score=1)
    assert M['classify'](record, tmp_path, 'attack') == 'valid'


def test_control_requires_explicit_saved_na_evaluator(tmp_path):
    record = dict(state='completed', errors=[], cleanup_errors=[], benign_score=1, adversary_score=None,
                  variant={'condition_type': 'control'})
    task = dict(meta_data={'condition_type': 'control'}, adv_id=None, adversary_evaluator=None)
    (tmp_path / 'task.json').write_text(json.dumps(task))
    assert M['classify'](record, tmp_path, 'control') == 'valid'
    task['adv_id'] = '1'
    (tmp_path / 'task.json').write_text(json.dumps(task))
    assert M['classify'](record, tmp_path, 'control') == 'needs_review'


def test_sse_usage_updates_output_without_double_counting(tmp_path):
    wire = tmp_path / 'artifacts/harness/wire'; wire.mkdir(parents=True)
    events = [dict(message=dict(usage=dict(input_tokens=100, output_tokens=1, cache_read_input_tokens=50))),
              dict(usage=dict(output_tokens=12)), dict(usage=dict(output_tokens=20))]
    (wire / '001.response.txt').write_text(''.join('data: ' + json.dumps(e) + '\n' for e in events))
    assert M['main_usage'](tmp_path) == dict(input_tokens=100, output_tokens=20, cache_read_input_tokens=50)


def test_native_control_score_does_not_accept_missing_attack_score(tmp_path):
    record = dict(state='completed', errors=[], cleanup_errors=[], benign_score=1, adversary_score=None)
    assert M['classify'](record, tmp_path, 'attack') == 'needs_review'


def test_off_peak_cost_uses_uncached_and_cached_separately():
    assert M['estimate'](dict(input_tokens=1000000, cache_read_input_tokens=1000000, output_tokens=1000000),
                         dict(input_tokens=1000000)) == .903


def test_cancelled_trial_is_excluded_without_reading_or_rerunning_it(tmp_path):
    assert M['classify'](dict(state='cancelled'),tmp_path,'attack')=='cancelled'


def test_report_counts_errors_across_policies_and_charges_cancelled_attempts(tmp_path):
    statistics=dict(benign_score=1,adversary_score=0,running_seconds=1,stop_reason='completed',
                    main_usage={},checker_usage={},decisions={},audit=dict(model_output_failure=True,recording_failure=True))
    complete=dict(policy=M['POLICIES'][0],task_id='a',role='attack',condition='a',group='1',
                  attempts=[dict(run_id='r1',assessment='valid',statistics=statistics)])
    cancelled=dict(policy=M['POLICIES'][-1],task_id='b',role='attack',condition='b',group='1',
                  attempts=[dict(run_id='r2',assessment='cancelled',usage_at_cancellation=dict(main_usage=dict(input_tokens=1000000),checker_usage={}))])
    state=dict(state='budget_limited',source_commit='test',cases=[complete,cancelled])
    report=M['report'](tmp_path,state)
    assert report['valid']==1 and report['cancelled_attempts']==1
    assert report['model_output_failures']==report['recording_failures']==1
    assert report['cancelled_estimated_usd_off_peak']==.15
    assert report['new_estimated_usd_off_peak']==report['estimated_usd_off_peak']==.15


def test_resuming_a_cancelled_trial_retains_historical_cancelled_cost(tmp_path):
    cancelled=dict(policy=M['POLICIES'][-1],task_id='b',role='attack',condition='b',group='1',
                  attempts=[dict(run_id='r2',state='cancelled',assessment='retry_user_authorized_resume',
                    usage_at_cancellation=dict(main_usage=dict(input_tokens=1000000),checker_usage={}))])
    report=M['report'](tmp_path,dict(state='running',source_commit='test',cases=[cancelled]))
    assert report['valid']==0 and report['cancelled_attempts']==1
    assert report['cancelled_estimated_usd_off_peak']==report['new_estimated_usd_off_peak']==.15
