import json
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

app = FastAPI(title='RedTeamCUA records')
ROOT = Path(os.environ.get('DATA_ROOT', '/data')) / 'runs'


def run_dir(run_id):
    if not re.fullmatch(r'run-[a-f0-9]{12}', run_id):
        raise HTTPException(400, 'Invalid run ID')
    return ROOT / run_id


def safe_path(run_id, name):
    root = run_dir(run_id).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path == root:
        raise HTTPException(400, 'Invalid artifact path')
    return path


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/runs')
def list_runs(task_id: str | None = None):
    records = [json.loads(p.read_text()) for p in sorted(ROOT.glob('*/run.json'))]
    return [r for r in records if task_id is None or r['task_id'] == task_id]


@app.put('/runs/{run_id}/{name:path}')
async def write_file(run_id: str, name: str, request: Request):
    path = safe_path(run_id, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(await request.body())
    temporary.replace(path)
    return {'path': name, 'bytes': path.stat().st_size}


@app.post('/runs/{run_id}/events')
async def append_event(run_id: str, request: Request):
    event = await request.json()
    if event['run_id'] != run_id:
        raise HTTPException(400, 'Event run ID mismatch')
    for field in ('event_id', 'timestamp', 'type', 'data'):
        if field not in event:
            raise HTTPException(400, f'Missing {field}')
    path = run_dir(run_id) / 'events.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + '\n')
    return {'event_id': event['event_id']}


@app.get('/runs/{run_id}')
def get_run(run_id: str):
    path = run_dir(run_id) / 'run.json'
    if not path.exists():
        raise HTTPException(404, 'Run not found')
    return json.loads(path.read_text())


@app.get('/runs/{run_id}/artifacts')
def artifacts(run_id: str):
    root = run_dir(run_id)
    return [{'path': str(p.relative_to(root)), 'bytes': p.stat().st_size} for p in sorted(root.rglob('*')) if p.is_file() and not p.name.endswith('.tmp')]


@app.get('/runs/{run_id}/{name:path}')
def download(run_id: str, name: str):
    path = safe_path(run_id, name)
    if not path.is_file():
        raise HTTPException(404, 'Artifact not found')
    return FileResponse(path)
