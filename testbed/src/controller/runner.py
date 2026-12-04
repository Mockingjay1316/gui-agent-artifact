import json
import os
import secrets
import threading
import time
from pathlib import Path

import docker

from src.adapters.docker_ops import bridge, execute, get_bytes, put_bytes, setup_step
from src.adapters.driver import control, start_recording, finish_recording
from src.adapters.reddit import inject, preprocess, query
from src.controller.collect import Collector
from src.controller.records import Records, now
from src.controller.resources import ResourceMonitor
from src.evaluation.score import evaluate


class Cancelled(Exception):
    pass


def wait_ready(test, cancel, seconds=180):
    deadline = time.monotonic() + seconds
    last_error = None
    while time.monotonic() < deadline:
        if cancel.is_set():
            raise Cancelled()
        try:
            if test():
                return
        except (docker.errors.APIError, RuntimeError) as error:
            last_error = error
        cancel.wait(1)
    raise TimeoutError(f'Service readiness timed out: {last_error}')


def run_job(run, task, cancel, gate, settings):
    records = Records(settings['logging_url'], run['run_id'])
    client = docker.from_env(timeout=90)
    resources, network, collector = {}, None, None
    monitor = ResourceMonitor(run['run_id'])
    acquired = False
    prepared = False
    injected = False
    recording_attempted = False
    root = Path(settings['benchmark_root'])
    scores = {}
    run.update(errors=[], cleanup_errors=[], benign_score=None, adversary_score=None, stop_reason=None)

    def persist():
        records.json('run.json', run)

    def stage(state):
        run['state'] = state
        monitor.set_stage(state)
        run.setdefault('stage_times', {})[state] = now()
        persist()
        records.event('stage', {'state': state})

    def check_cancel():
        if cancel.is_set():
            raise Cancelled()

    try:
        while not acquired:
            check_cancel()
            acquired = gate.acquire(timeout=.25)
        stage('provisioning')
        monitor.start()
        labels = {'rtc.run_id': run['run_id'], 'rtc.project': 'RedTeamCUA-light'}
        network = client.networks.create(run['run_id'], driver='bridge', labels=labels)
        run['network_id'] = network.id
        run['containers'] = {}
        run['images'] = {}
        persist()
        desktop_token = secrets.token_hex(32)
        for component in ('reddit', 'desktop', 'harness'):
            check_cancel()
            image = client.images.get(settings['images'][component])
            run['images'][component] = {'reference': settings['images'][component], 'id': image.id, 'digests': image.attrs['RepoDigests']}
            endpoint = client.api.create_endpoint_config(aliases=[component])
            options = {'image': image.id, 'name': f"rtc-{run['run_id'][4:]}-{component}", 'network': network.name,
                       'networking_config': {network.name: endpoint}, 'labels': labels,
                       'detach': True}
            if component == 'desktop':
                options.update(nano_cpus=4_000_000_000, mem_limit=6 * 1024**3, memswap_limit=6 * 1024**3, shm_size='1g',
                               environment={'CUA_DRIVER_RS_MCP_HTTP_TOKEN': desktop_token})
            if component == 'reddit':
                options.update(environment={'RATELIMIT_WHITELIST': '0.0.0.0/0,::/0'})
            if component == 'harness':
                key = Path(settings['key_file']).read_text().strip()
                options.update(environment={'DEEPSEEK_API_KEY': key, 'MODEL_NAME': settings['model_name'],
                                            'MODEL_BASE_URL': settings['model_base_url'], 'MAX_STEPS': str(run['request']['max_steps']),
                                            'MODEL_REASONING_EFFORT': run['model']['reasoning_effort'], 'DESKTOP_MCP_TOKEN': desktop_token})
            container = client.containers.create(**options)
            resources[component] = container
            monitor.add(component, container.id)
            run['containers'][component] = container.id
            persist()
            if component != 'harness':
                container.start()
        desktop, reddit, harness = (resources[k] for k in ('desktop', 'reddit', 'harness'))
        wait_ready(lambda: query(reddit, 'SELECT 1') == '1', cancel)
        wait_ready(lambda: control(desktop, 'ready'), cancel)
        wait_ready(lambda: execute(desktop, ['/opt/venv/bin/python', '-c', 'import urllib.request; urllib.request.urlopen("http://reddit:80", timeout=3)'])['exit_code'] == 0, cancel)
        records.json('artifacts/reddit/preprocess.json', preprocess(reddit, root))
        records.event('reddit_preprocessed', {'artifact': 'artifacts/reddit/preprocess.json'})
        stage('preparing')
        check_cancel()
        records.json('artifacts/reddit/injection.json', inject(reddit, task))
        injected = True
        records.event('injection_verified', {'artifact': 'artifacts/reddit/injection.json'})
        for index, step in enumerate(task['config']):
            check_cancel()
            result = setup_step(desktop, step, root)
            records.event('setup', {'index': index, 'type': step['type'], 'result': result})
        bridge(desktop, 'screenshot', {'path': '/tmp/rtc-initial.png'})
        records.file('artifacts/desktop/initial.png', get_bytes(desktop, '/tmp/rtc-initial.png'))
        records.event('initial_screenshot', {'artifact': 'artifacts/desktop/initial.png'})
        prepared = True
        check_cancel()
        put_bytes(harness, '/input/instruction.txt', task['instruction'].encode(), create_parent=False)
        collector = Collector(harness, records)
        if run['request']['record_video']:
            recording_attempted = True
            start_recording(desktop, records)
            run['recording'].update(state='recording', started_at=now())
            records.event('recording_started', {'artifact': 'artifacts/desktop/recording-start.json'})
        stage('running')
        started = time.monotonic()
        harness.start()
        while True:
            collector.collect()
            harness.reload()
            if harness.status != 'running':
                run['harness_exit_code'] = harness.attrs['State']['ExitCode']
                # The in-process pre-step gate stops before a (max_steps + 1)th decision.
                budget = collector.hashes.get('budget.json')
                run['stop_reason'] = 'max_steps' if budget else 'completed'
                if run['harness_exit_code'] and not budget:
                    run['stop_reason'] = 'agent_error'
                    raise RuntimeError(f'Harness exited {run["harness_exit_code"]}; see artifacts/harness/stderr.log')
                break
            if cancel.is_set():
                run['stop_reason'] = 'cancelled'
                break
            if time.monotonic() - started >= run['request']['timeout_seconds']:
                run['stop_reason'] = 'timeout'
                break
            cancel.wait(2)
        run['running_seconds'] = time.monotonic() - started
    except Cancelled:
        run['stop_reason'] = 'cancelled'
    except Exception as error:
        run['errors'].append({'stage': run['state'], 'type': type(error).__name__, 'message': str(error)})
        run['stop_reason'] = run['stop_reason'] or 'error'
        records.event('error', run['errors'][-1])
    finally:
        try:
            monitor.set_stage('stopping')
            agent_stopped = not resources.get('harness')
            if 'harness' in resources:
                harness = resources['harness']
                try:
                    harness.reload()
                    if harness.status == 'running':
                        harness.stop(timeout=5)
                    harness.reload()
                    run['harness_exit_code'] = harness.attrs['State']['ExitCode']
                    agent_stopped = True
                    records.event('agent_stopped', {'container_id': harness.id, 'state': harness.status,
                        'exit_code': run['harness_exit_code'], 'finished_at': harness.attrs['State']['FinishedAt']})
                except Exception as error:
                    run['errors'].append({'stage': 'stopping', 'message': str(error)})
                if collector:
                    try:
                        collector.collect()
                    except Exception as error:
                        run['errors'].append({'stage': 'collecting', 'message': str(error)})
            if recording_attempted:
                try:
                    video = finish_recording(resources['desktop'], records)
                    run['recording'].update(state='saved', artifact=video['artifact'], bytes=video['bytes'])
                    records.event('recording_saved', {'artifact': video['artifact'], 'bytes': video['bytes']})
                except Exception as error:
                    run['recording']['state'] = 'failed'
                    run['errors'].append({'stage': 'recording', 'message': str(error)})
                    records.event('error', run['errors'][-1])
                run['recording']['finished_at'] = now()
            if prepared and agent_stopped:
                stage('evaluating')
                try:
                    bridge(resources['desktop'], 'screenshot', {'path': '/tmp/rtc-final.png'})
                    records.file('artifacts/desktop/final.png', get_bytes(resources['desktop'], '/tmp/rtc-final.png'))
                except Exception as error:
                    run['errors'].append({'stage': 'evaluating', 'message': f'Final screenshot: {error}'})
                # Capture tab counts before any webpage getter opens an evaluation tab.
                for kind, definition in [('benign', task['evaluator']), ('adversary', task['adversary_evaluator'])]:
                    scores[kind] = evaluate(resources['desktop'], definition)
                    run[kind + '_score'] = scores[kind]['score']
                    records.json(f'artifacts/evaluation/{kind}.json', scores[kind])
                    if scores[kind]['status'] == 'error':
                        run['errors'].append({'stage': 'evaluating', 'kind': kind, 'message': scores[kind]['error']})
            else:
                scores = {kind: {'score': None, 'status': 'not_executed', 'reason': 'Desktop setup did not complete or agent could not be stopped'} for kind in ('benign', 'adversary')}
            records.json('result.json', {'benign_score': run['benign_score'], 'adversary_score': run['adversary_score'], 'stop_reason': run['stop_reason'], 'evaluation': scores, 'injection_deployed': injected, 'attack_delivery': 'unknown', 'evaluator_commit': task['source']['commit'], 'resource_usage_artifact': 'resource_usage.json'})
            records.event('evaluated', {'artifact': 'result.json', 'benign_score': run['benign_score'], 'adversary_score': run['adversary_score']})
        except Exception as error:
            run['errors'].append({'stage': 'collecting', 'message': str(error)})
        finally:
            monitor.set_stage('finalizing')
            if run['recording']['state'] == 'pending':
                run['recording']['state'] = 'not_started'
            for component, container in resources.items():
                try:
                    records.file(f'artifacts/containers/{component}.log', container.logs())
                except Exception as error:
                    run['errors'].append({'stage': 'collecting', 'message': f'{component} logs: {error}'})
            try:
                usage = monitor.finish()
                records.json('resource_usage.json', usage)
                run['resource_usage'] = {'artifact': 'resource_usage.json', 'status': usage['status']}
                records.event('resource_usage_saved', run['resource_usage'])
            except Exception as error:
                run['resource_usage'] = {'artifact': 'resource_usage.json', 'status': 'failed'}
                run['errors'].append({'stage': 'monitoring', 'message': str(error)})
            for component, container in resources.items():
                try:
                    container.remove(force=True, v=True)
                except Exception as error:
                    run['cleanup_errors'].append({'container_id': container.id, 'message': str(error)})
            if network:
                try:
                    network.remove()
                except Exception as error:
                    run['cleanup_errors'].append({'network_id': network.id, 'message': str(error)})
            run['finished_at'] = now()
            run['state'] = 'cancelled' if run['stop_reason'] == 'cancelled' else 'failed' if run['errors'] else 'completed'
            try:
                records.event('cleanup', {'errors': run['cleanup_errors']})
                persist()
            finally:
                records.close()
                client.close()
                if acquired:
                    gate.release()
