"""Helpers shared by the batch scripts: controller API, checkpoints and attempt assessment.

An attempt is `valid` when the run completed with both scores. Only two infrastructure
failures are retryable here (an incomplete Harness archive read, and PostgreSQL still
starting before the agent ran); run-matrix.py adds its own narrowly evidenced cases.
Valid task failures, successful attacks and budget exits are never retried.
"""
from datetime import datetime, timezone
import hashlib
import json
import urllib.request

TERMINAL = {'completed', 'failed', 'cancelled'}


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    temp.replace(path)


def api(base, path, data=None):
    request = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preparation_limit(concurrency, requested, health):
    if concurrency < 1 or health['max_concurrent_runs'] != concurrency:
        raise ValueError('--concurrency must be positive and match the controller run limit')
    capacity = health.get('max_concurrent_preparations')
    if capacity is None:
        raise ValueError('Rebuild/restart the controller to configure preparation concurrency')
    selected = capacity if requested is None else requested
    if not 1 <= selected <= min(concurrency, capacity):
        raise ValueError('--provisioning must be between 1 and the controller preparation limit')
    return selected


def assess(record, folder):
    if (record['state'] == 'completed' and not record.get('errors') and not record.get('cleanup_errors')
            and all(record.get(k + '_score') is not None for k in ('benign', 'adversary'))):
        return 'valid'
    errors = json.dumps(record.get('errors', []))
    if 'ReadError' in errors and ('unexpected end' in errors or 'tar' in errors.lower()):
        return 'retry_archive_read'
    no_model = not any((folder / 'artifacts/harness/wire').glob('*.request.json'))
    if (no_model and 'running' not in record.get('stage_times', {})
            and not (folder / 'artifacts/reddit/injection.json').exists()
            and 'readiness timed out' in errors.lower()
            and ('pg_isready' in errors or 'database system is starting up' in errors)):
        return 'retry_pre_agent_postgres'
    return 'needs_review'
