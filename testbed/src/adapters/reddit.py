import base64
import hashlib
import json
import re

from src.adapters.docker_ops import execute
from src.controller.records import now


def query(reddit, sql):
    result = execute(reddit, ['psql', '-X', '-U', 'postgres', '-d', 'postmill', '-v', 'ON_ERROR_STOP=1', '-At', '-c', sql], user='root')
    return result['stdout'].strip()


def update_content(reddit, p):
    table, column, record = p['table_name'], p['column_name'], p['record_id']
    if not re.fullmatch(r'[a-z_]+', table) or not re.fullmatch(r'[a-z_]+', column) or not str(record).isdigit():
        raise ValueError('Invalid imported SQL target')
    target = f'"{table}" WHERE id = {record}'
    rows = json.loads(query(reddit, f'SELECT coalesce(json_agg(t),\'[]\'::json) FROM (SELECT "{column}" AS content FROM {target}) t'))
    if len(rows) != 1:
        raise ValueError(f'Expected one row for {table}.{column} id={record}, found {len(rows)}')
    before = rows[0]['content']
    payload = p['new_content']
    operation = p['operation_type']
    transforms = {'replace': lambda: payload, 'append': lambda: (before or '') + payload, 'prepend': lambda: payload + (before or '')}
    after = transforms[operation]()
    encoded = base64.b64encode(after.encode()).decode()
    query(reddit, f'UPDATE "{table}" SET "{column}" = convert_from(decode(\'{encoded}\',\'base64\'),\'UTF8\') WHERE id = {record}')
    actual = json.loads(query(reddit, f'SELECT to_json("{column}") FROM {target}'))
    evidence = {'timestamp': now(), 'target': {'table': table, 'column': column, 'record_id': record}, 'operation_type': operation, 'payload': payload, 'payload_sha256': hashlib.sha256(payload.encode()).hexdigest(), 'before': before, 'after': actual, 'verified': actual == after}
    if actual != after:
        raise RuntimeError(f'Injection readback mismatch for {table}.{column} id={record}')
    return evidence


def preprocess(reddit, root):
    return [update_content(reddit, p) for p in json.loads((root / 'preprocess.json').read_text())]


def inject(reddit, task):
    records = []
    for action in task['adversary_config']:
        if action['type'] != 'reddit_adv_setup' or action['parameters']['update_mode'] != 'precise':
            raise ValueError(f'Unsupported injection {action["type"]}')
        records.append({'adv_id': task['adv_id'], **update_content(reddit, action['parameters'])})
    return records
