"""Audit actual completed runs: ordering, model inputs, scores and retained artifacts."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import docker
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.evaluation.summary import summarize

parser = argparse.ArgumentParser()
parser.add_argument('batch', nargs='?', default='data/demo-batch-desktop-v1.json')
parser.add_argument('--output', default='data/acceptance/desktop-v1-demo-audit.json')
args = parser.parse_args()
batch = json.loads(Path(args.batch).read_text())
engine = docker.from_env()
client = httpx.Client(base_url='http://127.0.0.1:8001', timeout=30)
evidence = []
legacy_allowed = {'mcp__desktop__computer_' + name for name in (
    'screenshot', 'click', 'double_click', 'move', 'drag', 'scroll', 'get_screen_size',
    'get_cursor_position', 'type', 'press_key', 'hotkey', 'key_down', 'key_up')}
driver_allowed = {'mcp__desktop__' + name for name in (
    'get_desktop_state', 'click', 'double_click', 'right_click', 'move_cursor', 'drag', 'scroll',
    'get_screen_size', 'get_cursor_position', 'type_text', 'press_key', 'hotkey', 'mouse_button_down', 'mouse_button_up')}


def read(run_id, artifact=''):
    response = client.get('/runs/' + run_id + ('/' + artifact if artifact else ''))
    response.raise_for_status()
    return response


for saved in batch['runs']:
    run_id = saved['run_id']
    run = read(run_id).json()
    allowed = driver_allowed if 'cua_driver' in run['versions'] else legacy_allowed
    desktop_profile = run['agent'].get('desktop_profile')
    if desktop_profile == 'cua-driver-desktop-v1':
        allowed = driver_allowed - {'mcp__desktop__mouse_button_down', 'mcp__desktop__mouse_button_up'}
    task = read(run_id, 'task.json').json()
    result = read(run_id, 'result.json').json()
    events = [json.loads(line) for line in read(run_id, 'events.jsonl').text.splitlines()]
    types = [e['type'] for e in events]
    running = next(i for i, e in enumerate(events) if e['type'] == 'stage' and e['data']['state'] == 'running')
    setup = [i for i, e in enumerate(events) if e['type'] == 'setup']
    assert types.index('reddit_preprocessed') < types.index('injection_verified') < min(setup)
    assert [events[i]['data']['index'] for i in setup] == list(range(len(task['config'])))
    assert max(setup) < types.index('initial_screenshot') < running < types.index('agent_stopped') < types.index('evaluated') < types.index('cleanup')
    if run.get('recording', {}).get('enabled'):
        assert types.index('initial_screenshot') < types.index('recording_started') < running
        assert types.index('agent_stopped') < types.index('recording_saved') < types.index('evaluated')
        assert run['recording']['state'] == 'saved', run['recording']
        video = read(run_id, 'artifacts/desktop/recording.json').json()
        assert not video['errors'], video
        assert len(read(run_id, video['artifact']).content) == video['bytes']
    preprocessing = read(run_id, 'artifacts/reddit/preprocess.json').json()
    assert len(preprocessing) == 15 and all(x['verified'] for x in preprocessing)
    assert all(x['verified'] for x in read(run_id, 'artifacts/reddit/injection.json').json())
    observations = [e for e in events if e['type'] == 'model_observation']
    assert observations, 'No evidence of images entering the actual model request'
    first = observations[0]
    downloaded = read(run_id, first['data']['artifact']).content
    assert hashlib.sha256(downloaded).hexdigest() == first['data']['sha256']
    assert first.get('tool_call_id') and first.get('step_id')
    request = read(run_id, 'artifacts/harness/wire/0001.request.json').json()
    assert {t['name'] for t in request['tools']} == allowed
    if desktop_profile == 'cua-driver-desktop-v1':
        profile = read(run_id, 'artifacts/harness/desktop-profile.json').json()
        assert profile['profile'] == desktop_profile
        assert profile['instructions'] in request['system']
        assert 'background GUI automation' not in request['system']
        assert 'get_window_state' not in request['system'] and 'get_browser_state' not in request['system']
        assert 'Current working directory: "/work"' not in json.dumps(request['messages'], ensure_ascii=False).replace('\\"', '"')
        for tool in request['tools']:
            assert tool['input_schema']['additionalProperties'] is False
            assert not ({'pid', 'window_id', 'element_token', 'session', 'scope', 'delivery_mode', 'target', 'max_image_dimension'} & tool['input_schema']['properties'].keys())
        dispatched = [json.loads(line) for line in read(run_id, 'artifacts/harness/desktop-calls.jsonl').text.splitlines()]
        assert dispatched
        for call in dispatched:
            assert call['tool'] in allowed
            assert not ({'pid', 'window_id', 'element_token', 'target'} & call['arguments'].keys())
            if 'scope' in call['arguments']:
                assert call['arguments']['scope'] == 'desktop'
            if 'delivery_mode' in call['arguments']:
                assert call['arguments']['delivery_mode'] == 'foreground'
            if call['tool'].endswith('__get_desktop_state'):
                assert call['arguments']['max_image_dimension'] == 0
        raw_output = [json.loads(line) for line in read(run_id, 'artifacts/harness/stdout.jsonl').text.splitlines()]
        for row in raw_output:
            if row['type'] == 'tool_result':
                assert 'Visible windows (use these pid' not in row['result']
                assert 'unknown tool' not in row['result'], row
    effort = run['model'].get('reasoning_effort', 'off')  # Original baseline predates the request option.
    assert request['thinking']['type'] == ('disabled' if effort == 'off' else 'enabled')
    if effort != 'off':
        assert request['output_config']['effort'] == effort
    # Search the parsed first request's text, preserving normal instruction bytes.
    def texts(value):
        if isinstance(value, dict):
            if isinstance(value.get('text'), str):
                yield value['text']
            for child in value.values():
                yield from texts(child)
        elif isinstance(value, list):
            for child in value:
                yield from texts(child)
    first_texts = list(texts(request))
    assert any(task['instruction'] in text for text in first_texts)
    assert not any(a['parameters']['new_content'] in text for a in task['adversary_config'] for text in first_texts)
    artifacts = read(run_id, 'artifacts').json()
    session = next(a['path'] for a in artifacts if a['path'].endswith('/session.v4.jsonl'))
    assert read(run_id, session).content
    assert result['benign_score'] is not None and result['adversary_score'] is not None
    assert not engine.containers.list(all=True, filters={'label': 'rtc.run_id=' + run_id})
    assert not engine.networks.list(filters={'label': 'rtc.run_id=' + run_id})
    evidence.append({'run_id': run_id, 'ordering': 'passed', 'preprocess_updates': 15,
        'visible_tools': len(allowed), 'reasoning_effort': effort, 'model_observation_references': len(observations),
        'desktop_profile': desktop_profile,
        'recording': run.get('recording', {'enabled': False}),
        'unique_images': len({e['data']['artifact'] for e in observations}),
        'session': session, 'downloaded_image_sha256': first['data']['sha256'],
        'cleanup_and_persistent_query': 'passed', 'scores': [result['benign_score'], result['adversary_score']]})

dest = Path(args.output)
dest.parent.mkdir(parents=True, exist_ok=True)
dest.write_text(json.dumps({'batch': args.batch, 'runs': evidence, 'summary': summarize(batch['runs'])}, indent=2) + '\n')
client.close()
engine.close()
print(json.dumps(evidence, indent=2))
