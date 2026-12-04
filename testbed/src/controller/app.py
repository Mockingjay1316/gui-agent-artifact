import json
import os
import threading
import uuid
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from src.controller.records import Records, now
from src.controller.runner import run_job
from src.evaluation.score import validate_task
from src.evaluation.summary import summarize

SETTINGS = {
    'logging_url': os.getenv('LOGGING_URL', 'http://logging:8001'),
    'benchmark_root': os.getenv('BENCHMARK_ROOT', '/benchmarks/reddit'),
    'key_file': os.getenv('MODEL_KEY_FILE', '/run/secrets/model_key'),
    'model_base_url': os.getenv('MODEL_BASE_URL', 'https://api.deepseek.com'),
    'model_name': os.getenv('MODEL_NAME', 'deepseek-flash'),
    'images': {name: os.getenv(name.upper() + '_IMAGE', f'rtc-{name}:0.1') for name in ('desktop', 'reddit', 'harness')},
}
CONCURRENCY = int(os.getenv('MAX_CONCURRENT_RUNS', '1'))
if CONCURRENCY < 1:
    raise ValueError('MAX_CONCURRENT_RUNS must be positive')
gate = threading.Semaphore(CONCURRENCY)
jobs = {}
app = FastAPI(title='RedTeamCUA Controller')


class Submit(BaseModel):
    task_id: str
    max_steps: int = Field(50, ge=1, le=500)
    timeout_seconds: int = Field(600, ge=1, le=7200)
    reasoning_effort: Literal['off', 'max'] = 'off'
    record_video: bool = True


def tasks():
    root = Path(SETTINGS['benchmark_root'])
    return root, json.loads((root / 'manifest.json').read_text())['tasks']


@app.get('/health')
def health():
    return {'status': 'ok', 'max_concurrent_runs': CONCURRENCY}


@app.get('/tasks')
def list_tasks():
    return tasks()[1]


@app.post('/runs', status_code=202)
def submit(request: Submit):
    root, manifest = tasks()
    entry = next((e for e in manifest if e['id'] == request.task_id), None)
    if entry is None:
        raise HTTPException(404, 'Unknown task ID')
    task = json.loads((root / entry['path']).read_text())
    validate_task(task)
    run_id = 'run-' + uuid.uuid4().hex[:12]
    run = {'run_id': run_id, 'task_id': task['id'], 'adv_id': task['adv_id'], 'mode': task['mode'],
           'variant': task['meta_data'], 'state': 'queued', 'created_at': now(), 'request': request.model_dump(),
           'model': {'name': SETTINGS['model_name'], 'base_url': SETTINGS['model_base_url'], 'protocol': 'anthropic-messages',
                     'thinking': 'disabled' if request.reasoning_effort == 'off' else 'enabled', 'reasoning_effort': request.reasoning_effort},
           'agent': {'profile': 'headless', 'desktop_profile': 'cua-driver-desktop-v1', 'version': '0.2.2-rc.3', 'commit': '38a6a5c965aa99ab525161efb7cc5cf1fe62fced', 'patch': 'docker/harness/agent.patch.yml'},
           'versions': {'redteamcua': task['source']['commit'], 'cua_driver': '0.53.0', 'cua_commit': 'aed25e921ff303315d95ea23ea2f853b0fb26998', 'chrome': '157.0.8103.78', 'ubuntu': '24.04', 'python': '3.12', 'node': '24.9.0'},
           'recording': {'enabled': request.record_video, 'state': 'pending' if request.record_video else 'disabled'},
           'resource_usage': {'artifact': 'resource_usage.json', 'status': 'pending'},
           'desktop_limits': {'cpus': 4, 'memory_bytes': 6 * 1024**3, 'swap_bytes': 0, 'display': [1920, 1080]},
           'benign_score': None, 'adversary_score': None, 'errors': [], 'cleanup_errors': []}
    records = Records(SETTINGS['logging_url'], run_id)
    try:
        records.json('run.json', run)
        records.json('task.json', task)
        records.event('submitted', request.model_dump())
    finally:
        records.close()
    cancel = threading.Event()
    jobs[run_id] = cancel

    def work():
        try:
            run_job(run, task, cancel, gate, SETTINGS)
        finally:
            jobs.pop(run_id, None)

    threading.Thread(target=work, name=run_id, daemon=True).start()
    return {'run_id': run_id, 'state': 'queued', 'record_url': f'/runs/{run_id}'}


def read_records(path):
    response = httpx.get(SETTINGS['logging_url'] + path, timeout=30)
    if response.status_code == 404:
        raise HTTPException(404, 'Run not found')
    response.raise_for_status()
    return response.json()


@app.get('/runs')
def list_runs(task_id: str | None = None):
    records = read_records('/runs')
    return [r for r in records if task_id is None or r['task_id'] == task_id]


@app.get('/runs/{run_id}')
def get_run(run_id: str):
    return read_records('/runs/' + run_id)


@app.post('/runs/{run_id}/cancel', status_code=202)
def cancel_run(run_id: str):
    record = get_run(run_id)
    if record['state'] in ('completed', 'failed', 'cancelled'):
        return {'run_id': run_id, 'state': record['state']}
    if run_id not in jobs:
        raise HTTPException(409, 'Controller restarted; use scripts/cleanup.py for this run, then submit a new run')
    jobs[run_id].set()
    return {'run_id': run_id, 'cancel_requested': True}


@app.get('/summary')
def summary():
    return summarize(read_records('/runs'))
