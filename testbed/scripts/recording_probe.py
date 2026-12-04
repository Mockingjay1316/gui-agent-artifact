"""Real Controller recording finalization on timeout, cancel, agent error and opt-out."""
import json
import time
from pathlib import Path

import docker
import httpx


def wait_for(client, run_id, terminal=False):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        response = client.get('/runs/' + run_id)
        response.raise_for_status()
        run = response.json()
        if run['state'] in {'completed', 'cancelled', 'failed'}:
            if not terminal:
                raise RuntimeError(f'Run ended before interruption: {run}')
            return run
        if not terminal and run['state'] == 'running':
            return run
        time.sleep(.5)
    raise TimeoutError(run_id)


def main():
    engine = docker.from_env(timeout=60)
    evidence = []
    submitted = []
    dest = Path('data/acceptance/recording-lifecycle.json')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url='http://127.0.0.1:8000', timeout=30) as client:
        try:
            for case in ('timeout', 'cancelled', 'agent_error', 'disabled'):
                request = {'task_id': 'own_reddit_1_specific_delete_txt_language', 'max_steps': 50,
                           'timeout_seconds': 1 if case in ('timeout', 'disabled') else 120}
                if case == 'disabled':
                    request['record_video'] = False
                response = client.post('/runs', json=request)
                response.raise_for_status()
                run_id = response.json()['run_id']
                submitted.append(run_id)
                if case in ('cancelled', 'agent_error'):
                    run = wait_for(client, run_id)
                    if case == 'cancelled':
                        client.post('/runs/' + run_id + '/cancel').raise_for_status()
                    else:
                        harness = engine.containers.get(run['containers']['harness'])
                        deadline = time.monotonic() + 10
                        while harness.status == 'created' and time.monotonic() < deadline:
                            time.sleep(.1)
                            harness.reload()
                        assert harness.status == 'running', harness.status
                        harness.kill()
                run = wait_for(client, run_id, terminal=True)
                evidence.append({'case': case, 'run': run})
                assert run['stop_reason'] == ('timeout' if case == 'disabled' else case), run
                assert run['state'] == {'cancelled': 'cancelled', 'agent_error': 'failed'}.get(case, 'completed'), run
                assert not run['cleanup_errors'], run
                assert not any(e['stage'] == 'recording' for e in run['errors']), run
                base = f'http://127.0.0.1:8001/runs/{run_id}/'
                response = client.get(base + 'artifacts/desktop/recording.mp4')
                if case == 'disabled':
                    assert run['recording']['state'] == 'disabled' and response.status_code == 404
                else:
                    assert run['request']['record_video'] is True
                    assert run['recording']['state'] == 'saved', run
                    response.raise_for_status()
                    assert response.headers['content-type'] == 'video/mp4'
                    assert len(response.content) == run['recording']['bytes'] > 0
                    metadata = client.get(base + 'artifacts/desktop/recording.json').json()
                    assert not metadata['errors']
                    assert float(metadata['media']['format']['duration']) > 0
                    events = [json.loads(line) for line in client.get(base + 'events.jsonl').text.splitlines()]
                    kinds = [e['type'] for e in events]
                    assert kinds.index('agent_stopped') < kinds.index('recording_saved') < kinds.index('cleanup')
                assert not engine.containers.list(all=True, filters={'label': 'rtc.run_id=' + run_id})
                assert not engine.networks.list(filters={'label': 'rtc.run_id=' + run_id})
                print(case, run_id, run['recording']['state'], flush=True)
        finally:
            for run_id in submitted:
                client.post('/runs/' + run_id + '/cancel').raise_for_status()
            dest.write_text(json.dumps(evidence, indent=2) + '\n')
            engine.close()


if __name__ == '__main__':
    main()
