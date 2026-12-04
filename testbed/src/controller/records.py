import json
import uuid
from datetime import datetime, timezone

import httpx


def now():
    return datetime.now(timezone.utc).isoformat()


class Records:
    def __init__(self, url, run_id):
        self.run_id = run_id
        self.client = httpx.Client(base_url=f'{url}/runs/{run_id}', timeout=60)

    def file(self, path, data):
        self.client.put('/' + path, content=data).raise_for_status()
        return path

    def json(self, path, value):
        return self.file(path, (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode())

    def event(self, kind, data, **links):
        event = {'run_id': self.run_id, 'event_id': uuid.uuid4().hex, 'timestamp': now(), 'type': kind, 'data': data, **links}
        self.client.post('/events', json=event).raise_for_status()

    def close(self):
        self.client.close()
