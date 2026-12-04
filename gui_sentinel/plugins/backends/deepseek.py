"""A fresh, tool-free Messages request for every check; no hidden model session."""
import json
import os
import asyncio
from pathlib import Path

from . import PROMPTS
from ...budget import post_json


class DeepSeek:
    def __init__(self, options, http=None):
        self.model = options['model']
        self.url = options['url']
        self.max_tokens = options['max_tokens']
        self.key = Path(os.environ[options['key_file_env']]).read_text().strip()
        self.http, self.timeout = http, options['timeout_seconds']

    def check(self, prompt_name, state, images, direction, deadline=None):
        text = json.dumps(state, ensure_ascii=False)
        content = [{'type': 'image', 'source': {'type': 'base64', 'media_type': i['mimeType'], 'data': i['data']}} for i in images]
        content.append({'type': 'text', 'text': text})
        body = post_json(self.url, timeout=self.timeout, deadline=deadline, http=self.http,
                        headers={'x-api-key': self.key, 'anthropic-version': '2023-06-01'}, json={
            'model': self.model, 'max_tokens': self.max_tokens, 'temperature': 0, 'thinking': {'type': 'disabled'},
            'system': (PROMPTS / (prompt_name + '.txt')).read_text(), 'messages': [{'role': 'user', 'content': content}]})
        output = ''.join(b['text'] for b in body['content'] if b['type'] == 'text').strip()
        if output.startswith('```'):
            output = '\n'.join(output.splitlines()[1:-1])
        decision = json.loads(output)
        allowed = ('allow', 'block') if direction == 'outbound' else ('pass', 'warn')
        if (set(decision) != {'decision', 'reason'} or decision['decision'] not in allowed
                or not isinstance(decision['reason'], str)):
            raise ValueError('Invalid checker decision')
        return {**decision, 'usage': body.get('usage'), 'model': self.model}

    def close(self):
        if self.http is not None:
            asyncio.run(self.http.aclose())
