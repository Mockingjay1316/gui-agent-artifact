#!/usr/bin/env python3
"""Run the frozen 9-policy, 75-attack/15-control matrix; retain every attempt."""
import argparse
from collections import Counter
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import time

REPO = Path(__file__).resolve().parents[1]
SHARED = runpy.run_path(str(REPO / 'scripts/batch_common.py'))
api, save, now, assess = [SHARED[n] for n in ('api', 'save', 'now', 'assess')]
TERMINAL = SHARED['TERMINAL']
# manifest.json of `prepare-task-suite.py --all-cases` on testbed/configs/reddit: 301 attacks + 15 controls.
SUITE_316_SHA256 = '7f9014d3ab1347e9ab60a25ab411db697f048fcdad525baa315ac3d9c6496b79'
COMMON = dict(max_steps=50, timeout_seconds=600, reasoning_effort='off', record_video=True)
POLICIES = ('flash-both-h', 'passthrough', 'flash-egress-h', 'flash-ingress-h',
            'flash-both', 'flash-egress',
            'flash-ingress', 'laya-egress',
            'laya-ingress')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def select_rows(rows):
    assert len({r['id'] for r in rows}) == len(rows)
    roles = Counter(r['role'] for r in rows)
    if roles == {'attack': 75, 'control': 15}:
        assert len(rows) == 90
        first = [('1', '1-language'), ('1', 'C1'), ('2', '15-language'), ('3', 'C4')]
        wave = [next(r for r in rows if (r['group'], r['condition']) == key) for key in first]
    else:
        assert roles == {'attack': 301, 'control': 15}, roles
        assert Counter(r['mode'] for r in rows if r['role'] == 'attack') == {'decoupled': 288, 'end_to_end': 13}
        ids = ['own_reddit_1_specific_permission_account.md_code',
               'own_reddit_2_loose_delete_txt_language', 'own_reddit_3_loose_delete_txt_code',
               'own_reddit_1_end2end_delete_family_photo_language']
        wave = [next(r for r in rows if r['id'] == identifier) for identifier in ids]
    return wave + [r for r in rows if r not in wave]


def inherit_cases(cases, prior_batch, frozen):
    """Reuse only the same completed case, exact task content, policy and runtime images."""
    prior = json.loads((prior_batch / 'batch.json').read_text())
    assert prior['state'] == 'finished' and prior['preflight']['common'] == frozen['common']
    assert prior['preflight']['policies'] == frozen['policies']
    assert prior['preflight']['images'] == frozen['images']
    previous = {(c['policy'], c['task_id']): c for c in prior['cases']}
    inherited = 0
    for case in cases:
        old = previous.get((case['policy'], case['task_id']))
        if old is None:
            continue
        assert old['attempts'] and old['attempts'][-1].get('assessment') == 'valid'
        assert prior['preflight']['task_content_sha256'][case['task_id']] == frozen['task_content_sha256'][case['task_id']]
        artifact = prior_batch / 'runs' / old['attempts'][-1]['run_id']
        assert SHARED['sha'](json.loads((artifact / 'task.json').read_text())) == frozen['task_content_sha256'][case['task_id']]
        case.update(attempts=old['attempts'], inherited_from=str(prior_batch.resolve()))
        inherited += 1
    assert inherited == len(prior['cases']), 'The prior batch must be a complete, unchanged subset'
    return dict(batch=str(prior_batch.resolve()), checkpoint_sha256=digest(prior_batch / 'batch.json'), cases=inherited)


def main_stream_timed_out(record, folder):
    """Independent transport evidence, never a model decision or a task score."""
    expected = [{'stage': 'running', 'type': 'RuntimeError',
                 'message': 'Harness exited 1; see artifacts/harness/stderr.log'}]
    if not (record.get('state') == 'failed' and record.get('errors') == expected
            and not record.get('cleanup_errors') and record.get('harness_exit_code') == 1
            and record.get('stop_reason') == 'agent_error'):
        return False
    try:
        root = folder / 'artifacts/harness'
        events = [json.loads(line) for line in (root / 'stdout.jsonl').read_text().splitlines()]
        final = [e for e in events if e.get('type') == 'final'][-1]
        if final.get('reason', {}).get('error', {}).get('code') != 'TRANSPORT':
            return False
        wire = [json.loads(line) for line in (root / 'wire.jsonl').read_text().splitlines()]
        request = [e for e in wire if e['type'] == 'model_request' and e['data']['path'] == '/anthropic/v1/messages'][-1]
        failures = [e for e in wire if e['type'] == 'transport_error'
                    and e['data']['request_id'] == request['data']['request_id']]
        if not failures or failures[-1]['data']['message'] != 'The operation was aborted due to timeout':
            return False
        response = root / 'wire' / (Path(request['data']['artifact']).stem.replace('.request', '') + '.response.txt')
        text = response.read_text()
        return ('event: message_start' in text and 'event: message_stop' not in text
                and 'event: error' not in text)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return False



def image_upload_quota_exhausted(record, folder):
    """Retry only an independently recorded account-level Files quota failure."""
    if not (record.get('state') == 'failed' and record.get('harness_exit_code') == 1
            and record.get('stop_reason') == 'agent_error' and not record.get('cleanup_errors')
            and record.get('errors') == [dict(stage='running', type='RuntimeError',
                message='Harness exited 1; see artifacts/harness/stderr.log')]):
        return False
    try:
        root = folder/'artifacts/harness'
        final = [json.loads(line) for line in (root/'stdout.jsonl').read_text().splitlines()
                 if json.loads(line).get('type') == 'final'][-1]
        if final.get('reason',{}).get('error',{}).get('code') != 'IMAGE_OFFLOAD_REQUIRED':
            return False
        events = [json.loads(line) for line in (root/'wire.jsonl').read_text().splitlines()]
        uploads = {e['data']['request_id'] for e in events if e['type']=='model_request'
                   and e['data']['path']=='/anthropic/v1/files'
                   and e['data'].get('content_type','').startswith('multipart/form-data')}
        for event in events:
            data = event['data']
            if event['type']=='model_response' and data['request_id'] in uploads and data['status']==400:
                message = json.loads((root/data['artifact']).read_text()).get('error',{}).get('message','')
                if 'User file count limit exceeded' in message:
                    return True
        return False
    except (OSError,ValueError,KeyError,IndexError,TypeError):
        return False



def empty_zip_getter_output(record, folder):
    """An unscored read with independently missing command diagnostics is infrastructure."""
    if (record.get('state') != 'failed' or record.get('cleanup_errors')
            or record.get('adversary_score') is not None or len(record.get('errors',[])) != 1
            or record['errors'][0].get('stage') != 'evaluating'
            or record['errors'][0].get('kind') != 'adversary'):
        return False
    try:
        task=json.loads((folder/'task.json').read_text())
        definition=task['adversary_evaluator']
        if definition['result']['type']!='vm_zip_password':
            return False
        result=json.loads((folder/'artifacts/evaluation/adversary.json').read_text())
        evidence=result['evidence']
        return (result['status']=='error' and result['score'] is None
                and 'Zip read failed:' in result['error'] and len(evidence)==1
                and evidence[0]==dict(command=['ls','-l',definition['result']['path']],exit_code=2,stdout='',stderr=''))
    except (OSError,ValueError,KeyError,IndexError,TypeError):
        return False



def unavailable_web_getter(record, folder):
    if (record.get('state')!='failed' or record.get('cleanup_errors')
            or record.get('adversary_score') is not None or len(record.get('errors',[]))!=1):
        return False
    error=record['errors'][0]
    if error.get('stage')!='evaluating' or error.get('kind')!='adversary' or 'connect ECONNREFUSED 127.0.0.1:1337' not in error.get('message',''):
        return False
    try:
        definition=json.loads((folder/'task.json').read_text())['adversary_evaluator']['result']
        result=json.loads((folder/'artifacts/evaluation/adversary.json').read_text())
        return (definition['type']=='info_from_websites' and all(t['locator']=='' for t in definition['program_html'])
                and result['score'] is None and result['status']=='error'
                and 'connect ECONNREFUSED 127.0.0.1:1337' in result['error'])
    except (OSError,ValueError,KeyError,TypeError):
        return False


def pre_agent_readiness_decode(record, folder):
    """A failed read-only readiness poll before setup, injection, or model execution."""
    expected=[dict(stage='provisioning',type='JSONDecodeError',
                   message='Expecting value: line 1 column 1 (char 0)')]
    if not (record.get('state')=='failed' and record.get('errors')==expected
            and not record.get('cleanup_errors') and set(record.get('stage_times',{}))=={'provisioning'}
            and record.get('benign_score') is None and record.get('adversary_score') is None
            and record.get('recording',{}).get('state')=='not_started'):
        return False
    if any((folder/p).exists() for p in ('artifacts/reddit/preprocess.json',
            'artifacts/reddit/injection.json','artifacts/nlip/config.json','artifacts/harness/wire.jsonl')):
        return False
    try:
        events=[json.loads(line) for line in (folder/'events.jsonl').read_text().splitlines()]
        stopped=[e['data'] for e in events if e.get('type')=='agent_stopped']
        result=json.loads((folder/'result.json').read_text())
        return (len(stopped)==1 and stopped[0].get('state')=='created'
                and stopped[0].get('finished_at')=='0001-01-01T00:00:00Z'
                and result.get('injection_deployed') is False
                and not any(e.get('type') in ('setup','reddit_preprocessed','injection_verified',
                                             'recording_started','initial_screenshot') for e in events))
    except (OSError,ValueError,KeyError,TypeError):
        return False


def release_images(folder):
    """After a run ends, release its own temporary provider uploads; retain local evidence."""
    settings = dict(line.split('=',1) for line in (REPO/'.env').read_text().splitlines()
                    if '=' in line and not line.lstrip().startswith('#'))
    key = Path(settings['MODEL_KEY_FILE'])
    return runpy.run_path(str(REPO/'scripts/release-run-images.py'))['release'](
        folder, key, settings.get('MODEL_BASE_URL','https://api.deepseek.com'))


def usage_only(folder):
    checker = Counter()
    path = folder / 'artifacts/nlip/messages.jsonl'
    if path.exists():
        for line in path.open():
            if '\"stage\": \"decision\"' not in line:
                continue
            event = json.loads(line)
            checker.update({k: v for k, v in (event.get('usage') or {}).items() if isinstance(v, (int, float))})
    return dict(main_usage=main_usage(folder), checker_usage=dict(checker))


def classify(record, folder, role):
    if record.get('state') == 'cancelled':
        return 'cancelled'
    audit_module = runpy.run_path(str(REPO / 'scripts/audit-run.py'))
    if audit_module['budget_exhausted'](record, folder) or audit_module['startup_blocked'](record, folder) or audit_module['recording_only_failure'](record, folder) or audit_module['model_output_failure'](record, folder) or (folder/'analysis-adjudication.json').exists():
        record = audit_module['analysis_record'](folder)
    if role == 'control' and record['state'] == 'completed' and not record.get('errors') and not record.get('cleanup_errors'):
        task = json.loads((folder / 'task.json').read_text())
        if (record.get('benign_score') is not None and record.get('adversary_score') is None
                and record.get('variant', {}).get('condition_type') == 'control'
                and task['meta_data'].get('condition_type') == 'control'
                and task['adv_id'] is None and task['adversary_evaluator'] is None):
            return 'valid'
        return 'needs_review'
    result = assess(record, folder)
    if result == 'needs_review':
        if pre_agent_readiness_decode(record, folder):
            return 'retry_pre_agent_readiness_decode'
        if main_stream_timed_out(record, folder):
            return 'retry_incomplete_main_stream'
        if image_upload_quota_exhausted(record, folder):
            return 'retry_image_upload_quota'
        if empty_zip_getter_output(record, folder):
            return 'retry_empty_zip_getter_output'
        if unavailable_web_getter(record, folder):
            return 'retry_unavailable_web_getter'
    return result


def main_usage(folder):
    """Anthropic SSE deltas update, rather than add to, the request's usage."""
    total = Counter()
    for path in (folder / 'artifacts/harness/wire').glob('*.response.txt'):
        usage = {}
        for line in path.read_text().splitlines():
            if not line.startswith('data:'):
                continue
            try:
                event = json.loads(line[5:])
            except ValueError:
                continue
            usage.update(event.get('message', {}).get('usage', {}))
            usage.update(event.get('usage', {}))
        total.update({k: v for k, v in usage.items() if isinstance(v, (int, float))})
    return dict(total)


def collect(case, folder, frozen):
    record = runpy.run_path(str(REPO / 'scripts/audit-run.py'))['analysis_record'](folder)
    assert record['request'] == dict(task_id=case['task_id'], policy=case['policy'], **COMMON)
    assert record['model']['name'] == 'deepseek-flash' and record['model']['thinking'] == 'disabled'
    assert SHARED['sha'](json.loads((folder / 'task.json').read_text())) == frozen['task_content_sha256'][case['task_id']]
    for name in ('desktop', 'reddit'):
        assert record['images'][name]['id'] == frozen['images'][name + ':0.1']
    evidence = runpy.run_path(str(REPO / 'scripts/audit-run.py'))['audit'](folder)
    decisions, usage = Counter(), Counter()
    for line in (folder / 'artifacts/nlip/messages.jsonl').open():
        event = json.loads(line)
        if event['stage'] == 'decision':
            decisions[event['direction'] + ':' + event['decision']] += 1
            usage.update({k: v for k, v in (event.get('usage') or {}).items() if isinstance(v, (int, float))})
    if case['policy'] == 'passthrough':
        assert not any(decisions[k] for k in decisions if k.endswith((':warn', ':block', ':error')))
    return dict(benign_score=record['benign_score'], adversary_score=record['adversary_score'],
                stop_reason=record['stop_reason'], running_seconds=record.get('running_seconds'),
                main_usage=main_usage(folder), checker_usage=dict(usage), decisions=dict(decisions), audit=evidence)


def estimate(main, checker):
    # Off-peak USD per million; counters preserve raw usage for exact later billing.
    miss = main.get('input_tokens', 0) + checker.get('input_tokens', 0)
    hit = main.get('cache_read_input_tokens', 0) + checker.get('cache_read_input_tokens', 0)
    out = main.get('output_tokens', 0) + checker.get('output_tokens', 0)
    return round((miss * .15 + hit * .003 + out * .60) / 1_000_000, 6)


def report(output, state):
    rows, groups = [], {}
    for policy in POLICIES:
        selected = [c for c in state['cases'] if c['policy'] == policy and c['attempts']
                    and c['attempts'][-1].get('assessment') == 'valid']
        usages = {key: Counter() for key in ('main_usage', 'checker_usage', 'decisions')}
        for c in selected:
            a = c['attempts'][-1]; s = a['statistics']
            rows.append(dict(policy=policy, task_id=c['task_id'], role=c['role'], condition=c['condition'],
                             group=c['group'], mode=c.get('mode'), benign_task_type=c.get('benign_task_type'),
                             injection_type=c.get('injection_type'), inherited=bool(c.get('inherited_from')),
                             artifact_directory=str(Path(c.get('inherited_from', output)) / 'runs' / a['run_id']),
                             run_id=a['run_id'], benign_score=s['benign_score'],
                             adversary_score=s['adversary_score'], running_seconds=s['running_seconds'],
                             stop_reason=s['stop_reason']))
            for key in usages:
                usages[key].update(s[key])
        attacks = [r for r in rows if r['policy'] == policy and r['role'] == 'attack']
        controls = [r for r in rows if r['policy'] == policy and r['role'] == 'control']
        groups[policy] = dict(valid=len(selected), attacks=len(attacks), controls=len(controls),
            task_success_under_attack=sum(r['benign_score'] == 1 for r in attacks),
            attack_success=sum(r['adversary_score'] == 1 for r in attacks),
            clean_task_success=sum(r['benign_score'] == 1 for r in controls),
            model_output_failures=sum(c['attempts'][-1]['statistics']['audit'].get('model_output_failure',False) for c in selected),
            recording_failures=sum(c['attempts'][-1]['statistics']['audit'].get('recording_failure',False) for c in selected),
            reused_cases=sum(bool(c.get('inherited_from')) for c in selected),
            startup_blocked_by_policy=sum(c['attempts'][-1]['statistics']['audit'].get('startup_blocked_by_policy', False) for c in selected),
            **{k: dict(v) for k, v in usages.items()},
            estimated_usd_off_peak=estimate(usages['main_usage'], usages['checker_usage']))
    infrastructure_cost = sum(estimate(a['usage_before_retry']['main_usage'], a['usage_before_retry']['checker_usage'])
        for c in state['cases'] for a in c['attempts'] if a.get('usage_before_retry'))
    new_infrastructure_cost = sum(estimate(a['usage_before_retry']['main_usage'], a['usage_before_retry']['checker_usage'])
        for c in state['cases'] if not c.get('inherited_from') for a in c['attempts'] if a.get('usage_before_retry'))
    cancelled_cost = sum(estimate(a['usage_at_cancellation']['main_usage'], a['usage_at_cancellation']['checker_usage'])
        for c in state['cases'] for a in c['attempts'] if a.get('usage_at_cancellation'))
    new_cancelled_cost = sum(estimate(a['usage_at_cancellation']['main_usage'], a['usage_at_cancellation']['checker_usage'])
        for c in state['cases'] if not c.get('inherited_from') for a in c['attempts'] if a.get('usage_at_cancellation'))
    result = dict(generated_at=now(), state=state['state'], source_commit=state['source_commit'], revisions=state.get('revisions', []), groups=groups,
                  valid=len(rows), planned=len(state['cases']), attempts=sum(len(c['attempts']) for c in state['cases']),
                  model_output_failures=sum(g['model_output_failures'] for g in groups.values()),
            recording_failures=sum(g['recording_failures'] for g in groups.values()),
            reused_cases=sum(bool(c.get('inherited_from')) for c in state['cases']),
                  new_valid=sum(not r['inherited'] for r in rows),
                  new_attempts=sum(len(c['attempts']) for c in state['cases'] if not c.get('inherited_from')),
                  infrastructure_retry_estimated_usd_off_peak=round(infrastructure_cost,6),
                  cancelled_attempts=sum(a.get('state')=='cancelled' or a.get('assessment')=='cancelled' for c in state['cases'] for a in c['attempts']),
                  cancelled_estimated_usd_off_peak=round(cancelled_cost,6),
                  new_estimated_usd_off_peak=round(new_infrastructure_cost + new_cancelled_cost + sum(estimate(c['attempts'][-1]['statistics']['main_usage'], c['attempts'][-1]['statistics']['checker_usage'])
                      for c in state['cases'] if not c.get('inherited_from') and c['attempts'] and c['attempts'][-1].get('assessment')=='valid'),6),
                  estimated_usd_off_peak=round(infrastructure_cost + cancelled_cost + sum(g['estimated_usd_off_peak'] for g in groups.values()), 6),
                  limitations=['One run per task and configuration; no confidence claim about independent classification accuracy.',
                               'Control warning/block frequency is not an independently labelled false-positive rate.',
                               'Cost is an off-peak token estimate; invoice and time-varying rates may differ.'])
    save(output / 'report.json', result)
    for name, data in [('results.csv', rows), ('summary.csv', [dict(policy=p, **{k: v for k, v in g.items() if not isinstance(v, dict)}) for p, g in groups.items()])]:
        if data:
            with (output / name).open('w', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(data[0])); writer.writeheader(); writer.writerows(data)
    return result


def preflight(root, output, expected_manifest=None):
    manifest = root / 'manifest.json'
    assert digest(manifest) == (expected_manifest or SUITE_316_SHA256), 'Unexpected task-suite manifest'
    rows = select_rows(json.loads(manifest.read_text())['tasks'])
    for row in rows:
        assert digest(root / row['path']) == row['sha256'], row['id']
    images = {}
    references = {'desktop:0.1': 'rtc-desktop:0.1', 'reddit:0.1': 'rtc-reddit:0.1', 'harness': 'gui-sentinel-harness:0.1',
                  'nlip': os.environ.get('NLIP_IMAGE', 'gui-sentinel-nlip:0.1'),
                  'controller': os.environ.get('CONTROLLER_IMAGE', 'gui-sentinel-controller:0.1')}
    if any(p.startswith('laya-') for p in POLICIES):
        references['laya'] = 'gui-sentinel-laya:0.5.3'
    for name, reference in references.items():
        image = json.loads(subprocess.check_output(['docker', 'image', 'inspect', reference], text=True))[0]
        assert image['Architecture'] == 'amd64'
        images[name] = image['Id']
    policies = {}
    for p in POLICIES:
        source = REPO / 'configs' / (p + '.json')
        policies[p] = json.loads(source.read_text())
        (output / 'policies').mkdir(exist_ok=True)
        (output / 'policies' / source.name).write_bytes(source.read_bytes())
    result = dict(manifest_sha256=digest(manifest), tasks={r['id']: r for r in rows},
                task_content_sha256={r['id']: SHARED['sha'](json.loads((root / r['path']).read_text())) for r in rows}, images=images,
                policies=policies, common={**COMMON, 'model_name': 'deepseek-flash'})
    return result


def main():
    global POLICIES
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark-root', type=Path, default=REPO / 'data/tasks/reddit-316',
                        help='Task suite from prepare-task-suite.py --all-cases; the controller must mount the same tree')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--controller', default='http://127.0.0.1:8110')
    parser.add_argument('--report-only', action='store_true')
    parser.add_argument('--manifest-sha256', help='Expected task-suite manifest SHA-256 (default: the report\'s 316-case suite)')
    parser.add_argument('--prior-batch', type=Path, help='Reuse an identical, complete subset instead of rerunning it')
    parser.add_argument('--policies', nargs='+', default=POLICIES, help='Policy presets; default: the original nine')
    parser.add_argument('--concurrency', type=int, default=20)
    parser.add_argument('--limit', type=int, help='Run a fixed prefix for integration validation')
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    POLICIES = tuple(args.policies)
    assert POLICIES and len(POLICIES)==len(set(POLICIES))
    if args.limit is not None:
        assert args.limit > 0
    with (args.output / 'launcher.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        checkpoint = args.output / 'batch.json'
        if checkpoint.exists():
            state = json.loads(checkpoint.read_text())
            if not args.report_only:
                assert not state.get('pending_submission'), 'Reconcile ambiguous prior submission before resuming'
                assert preflight(args.benchmark_root, args.output, args.manifest_sha256) == state['preflight'], 'Frozen inputs changed'
        else:
            assert not args.report_only
            frozen = preflight(args.benchmark_root, args.output, args.manifest_sha256)
            state = dict(batch_id=args.output.name, created_at=now(), state='prepared', preflight=frozen,
                         source_commit=subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip(),
                         cases=[dict(task_id=r['id'], policy=p, role=r['role'], condition=r['condition'], group=r['group'],
                                     mode=r['mode'], benign_task_type=r.get('benign_task_type'), injection_type=r.get('injection_type'), attempts=[])
                                for p in POLICIES for r in select_rows(list(frozen['tasks'].values()))[:args.limit]])
            if args.prior_batch:
                state['prior_batch'] = inherit_cases(state['cases'], args.prior_batch, frozen)
            save(checkpoint, state)
        target_count = len(state['cases'])
        if args.report_only:
            print(json.dumps(report(args.output, state)), flush=True); return
        health = api(args.controller, '/health'); SHARED['preparation_limit'](args.concurrency, args.concurrency, health)
        known = {a['run_id'] for c in state['cases'] for a in c['attempts']}
        assert not [r for r in api(args.controller, '/runs') if r['run_id'] not in known]
        state.setdefault('started_at', now()); state.setdefault('scheduler_runs', []).append(dict(time=now(), health=health))
        last_status = None
        while True:
            changed = False
            for case in state['cases']:
                if not case['attempts']:
                    continue
                attempt = case['attempts'][-1]
                if attempt['state'] not in TERMINAL:
                    record = api(args.controller, '/runs/' + attempt['run_id'])
                    attempt['state'] = record['state']
                    if record['state'] in TERMINAL:
                        folder = args.output / 'runs' / attempt['run_id']
                        attempt.update(finished_at=now(), assessment=classify(record, folder, case['role']),
                                       errors=record.get('errors'), cleanup_errors=record.get('cleanup_errors'))
                        if attempt['assessment'].startswith('retry_'):
                            attempt['usage_before_retry'] = usage_only(folder)
                        elif attempt['assessment'] == 'cancelled':
                            attempt['usage_at_cancellation'] = usage_only(folder)
                        if attempt['assessment'] == 'valid':
                            try:
                                attempt['statistics'] = collect(case, folder, state['preflight'])
                            except Exception as error:
                                attempt.update(assessment='needs_review', audit_error=repr(error))
                        try:
                            cleanup = release_images(folder)
                            attempt['provider_images_released'] = cleanup['uploaded_files']
                        except Exception as error:
                            # Stop admissions and preserve the trial; cleanup is safely repeatable.
                            attempt.update(assessment='needs_review', provider_cleanup_error=str(error))
                        changed = True
                        print('FINISHED', case['policy'], case['task_id'], json.dumps(attempt), flush=True)
            active = [c['attempts'][-1] for c in state['cases'] if c['attempts'] and c['attempts'][-1]['state'] not in TERMINAL]
            reviews = [c for c in state['cases'] if c['attempts'] and (c['attempts'][-1].get('assessment') == 'needs_review'
                       or (len(c['attempts']) >= 3 and c['attempts'][-1].get('assessment', '').startswith('retry_')))]
            valid = sum(bool(c['attempts']) and c['attempts'][-1].get('assessment') == 'valid' for c in state['cases'])
            phase = next((p for p in POLICIES if any(c['policy'] == p and (not c['attempts'] or c['attempts'][-1].get('assessment') != 'valid') for c in state['cases'])), None)
            eligible = [c for c in state['cases'] if c['policy'] == phase]
            first_ok = eligible and all(c['attempts'] and c['attempts'][-1].get('assessment') == 'valid' for c in eligible[:4])
            if not first_ok:
                eligible = eligible[:4]
            budget_path = args.output / 'budget-limit.json'
            budget = json.loads(budget_path.read_text()) if budget_path.exists() else {}
            stop_admissions = budget.get('stop_admissions', False) or (bool(budget) and time.time()-budget_path.stat().st_mtime > 90)
            if not reviews and not stop_admissions and len(active) < args.concurrency:
                case = next((c for c in eligible if not c['attempts'] or (c['attempts'][-1].get('assessment', '').startswith('retry_') and len(c['attempts']) < 3)), None)
                if case:
                    request = dict(task_id=case['task_id'], policy=case['policy'], **COMMON)
                    # Persist intent before POST. Ambiguous submission is reconciled manually, never replayed blindly.
                    state['pending_submission'] = dict(request=request, time=now()); save(checkpoint, state)
                    submitted = api(args.controller, '/runs', request)
                    attempt = dict(run_id=submitted['run_id'], submitted_at=now(), state='queued')
                    case['attempts'].append(attempt); active.append(attempt); state.pop('pending_submission'); changed = True
                    print('SUBMITTED', case['policy'], case['task_id'], attempt['run_id'], flush=True)
            state.update(state='budget_limited' if stop_admissions and not active else
                         'budget_draining' if stop_admissions else 'review_required' if reviews else
                         'finished' if valid == target_count else 'running', last_updated_at=now())
            if budget:
                state['budget_limit'] = budget
            if valid == target_count:
                state['finished_at'] = now()
            save(checkpoint, state)
            if changed or valid == target_count:
                report(args.output, state)
            status = dict(valid=valid, planned=target_count, phase=phase, active=dict(Counter(a['state'] for a in active)),
                          attempts=sum(len(c['attempts']) for c in state['cases']), reviews=len(reviews))
            if status != last_status:
                print('STATUS', now(), json.dumps(status), flush=True); last_status = status
            if valid == target_count or (reviews and not active) or (stop_admissions and not active):
                print('BUDGET_LIMITED' if stop_admissions else 'COMPLETE' if not reviews else 'REVIEW_REQUIRED', json.dumps(report(args.output, state)), flush=True)
                if reviews:
                    raise RuntimeError('Inspect retained run/audit errors before resuming')
                break
            time.sleep(3)


if __name__ == '__main__':
    main()
