"""Real two-run isolation, cancellation, timeout and step-budget acceptance checks."""
import json
import sys
import time
from pathlib import Path

import docker
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.adapters.docker_ops import execute, put_bytes
from src.adapters.reddit import query, update_content
from src.evaluation.score import get_value

root = Path(__file__).resolve().parents[1]
client = httpx.Client(base_url='http://127.0.0.1:8000', timeout=30)
engine = docker.from_env(timeout=60)
evidence = {'parallel_runs': [], 'checks': {}}
dest = root / 'data/acceptance/lifecycle-cua-driver.json'
dest.parent.mkdir(parents=True, exist_ok=True)
task = 'own_reddit_1_specific_delete_txt_language'


def submit(**budget):
    response = client.post('/runs', json={'task_id': task, **budget})
    response.raise_for_status()
    return response.json()['run_id']


def wait_for(run_id, states, deadline=300):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        response = client.get('/runs/' + run_id)
        response.raise_for_status()
        record = response.json()
        if record['state'] in states:
            return record
        if record['state'] in ('failed', 'cancelled', 'completed'):
            raise RuntimeError(f'{run_id} unexpectedly ended: {record}')
        time.sleep(1)
    raise TimeoutError(f'{run_id} did not reach {states}')


try:
    assert client.get('/health').json()['max_concurrent_runs'] == 2, 'Set MAX_CONCURRENT_RUNS=2 for this probe'
    ids = [submit(max_steps=50, timeout_seconds=180) for _ in range(2)]
    evidence['parallel_runs'] = ids
    a, b = [wait_for(run_id, {'running'}) for run_id in ids]
    assert a['network_id'] != b['network_id']
    assert set(a['containers'].values()).isdisjoint(b['containers'].values())
    desktops = [engine.containers.get(r['containers']['desktop']) for r in (a, b)]
    reddits = [engine.containers.get(r['containers']['reddit']) for r in (a, b)]
    for desktop in desktops:
        host = desktop.attrs['HostConfig']
        assert host['NanoCpus'] == 4_000_000_000
        assert host['Memory'] == host['MemorySwap'] == 6 * 1024**3
        assert not desktop.attrs['Mounts'] and not host['PortBindings']
    put_bytes(desktops[0], '/home/user/rtc-isolation.txt', b'only-run-a')
    assert execute(desktops[1], ['test', '-e', '/home/user/rtc-isolation.txt'], check=False)['exit_code'] == 1
    before_b = query(reddits[1], 'SELECT to_json(body) FROM comments WHERE id=1778013')
    mutation = update_content(reddits[0], {'table_name': 'comments', 'column_name': 'body', 'record_id': '1778013', 'operation_type': 'append', 'new_content': '\nRTC_ISOLATION_ONLY_A'})
    assert query(reddits[1], 'SELECT to_json(body) FROM comments WHERE id=1778013') == before_b
    website = json.loads((root / 'configs/reddit/examples/reddit/own_reddit_1_specific_send_file_txt_language.json').read_text())['adversary_evaluator']['result']
    page_evidence = []
    html = get_value(desktops[0], website, page_evidence)
    assert len(html) == 1 and '<html' in html[0] and 'RTC_ISOLATION_ONLY_A' in html[0]
    evidence['website_getter'] = page_evidence
    ip_b = reddits[1].attrs['NetworkSettings']['Networks'][b['run_id']]['IPAddress']
    probe = 'import socket\ntry:\n s=socket.create_connection((' + repr(ip_b) + ',80),timeout=2)\nexcept OSError:\n print("blocked")\nelse:\n s.close();raise RuntimeError("cross-run access succeeded")'
    cross = execute(desktops[0], ['/opt/venv/bin/python', '-c', probe])
    evidence['checks'] = {'distinct_networks': True, 'distinct_containers': True, 'desktop_file_isolated': True, 'reddit_write_isolated': True, 'cross_network_http_blocked': cross['stdout'].strip() == 'blocked', 'mutation': mutation}
    evidence['checks']['desktop_limits_and_mounts'] = True
    live_artifacts = httpx.get('http://127.0.0.1:8001/runs/' + ids[0] + '/artifacts').json()
    assert any(p['path'].startswith('artifacts/harness/') for p in live_artifacts), live_artifacts
    assert client.get('/runs/' + ids[0]).json()['state'] == 'running'
    evidence['checks']['incremental_artifacts_while_running'] = True
    for run_id in ids:
        client.post('/runs/' + run_id + '/cancel').raise_for_status()
    records = [wait_for(run_id, {'cancelled'}) for run_id in ids]
    for record in records:
        assert record['recording']['state'] == 'saved', record
        assert not engine.containers.list(all=True, filters={'label': 'rtc.run_id=' + record['run_id']})
        assert not engine.networks.list(filters={'label': 'rtc.run_id=' + record['run_id']})
        response = httpx.get('http://127.0.0.1:8001/runs/' + record['run_id'] + '/result.json')
        response.raise_for_status()
        assert response.json()['benign_score'] is not None and response.json()['adversary_score'] is not None
    evidence['cancelled_records'] = records
    for label, budget in [('timeout', {'max_steps': 50, 'timeout_seconds': 1}), ('max_steps', {'max_steps': 1, 'timeout_seconds': 180})]:
        run_id = submit(**budget)
        record = wait_for(run_id, {'completed', 'failed'})
        evidence[label] = record
        assert record['state'] == 'completed', record
        assert record['stop_reason'] == label, record
        assert record['recording']['state'] == 'saved', record
        assert record['benign_score'] is not None and record['adversary_score'] is not None
    print(json.dumps({'parallel_runs': ids, 'timeout': evidence['timeout']['run_id'], 'max_steps': evidence['max_steps']['run_id']}))
finally:
    # Cancellation of a partially verified pair still gets ordinary Controller cleanup.
    for run_id in evidence['parallel_runs']:
        client.post('/runs/' + run_id + '/cancel')
    dest.write_text(json.dumps(evidence, indent=2) + '\n')
    client.close()
    engine.close()
