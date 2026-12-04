"""Exercise all preset request paths with local HTTP fixtures, never paid models."""
import json
from pathlib import Path

import httpx
import pytest

from gui_sentinel.plugins.backends.deepseek import DeepSeek
from gui_sentinel.plugins.backends.laya import Laya
from tests import fake_driver
from tests.test_agent_edge import rpc
from tests.test_policies import chain

CONFIGS = Path(__file__).resolve().parents[1] / 'configs'
NO_HISTORY = {'flash-both', 'flash-egress', 'flash-ingress', 'laya-egress', 'laya-ingress'}
EXPECTED = {
    'passthrough': 0,
    'flash-both-h': 12,
    'flash-egress-h': 6,
    'flash-ingress-h': 6,
    'flash-both': 12,
    'flash-egress': 6,
    'flash-ingress': 6,
    'laya-egress': 6,
    'laya-ingress': 7,
}


@pytest.mark.parametrize('preset', sorted(EXPECTED))
def test_each_preset_sends_only_its_configured_evidence(tmp_path, monkeypatch, preset):
    assert set(EXPECTED) == {p.stem for p in CONFIGS.glob('*.json')}
    config = json.loads((CONFIGS / (preset + '.json')).read_text())
    tools = [*fake_driver.TOOLS, *[
        {'name': f'tool_{i}', 'description': f'CATALOG_SCHEMA_{i} ' + 'schema details ' * 180,
         'inputSchema': {'type': 'object', 'properties': {}}} for i in range(63)]]
    monkeypatch.setattr(fake_driver, 'TOOLS', tools)
    key = tmp_path / 'fixture-key'; key.write_text('local-fixture-only')
    monkeypatch.setenv('CHECKER_KEY_FILE', str(key))
    monkeypatch.setenv('LAYA_URL', 'http://laya-fixture/v1/systemone')
    requests, states, image_counts = [], [], []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if 'messages' in body:
            content = body['messages'][-1]['content']
            images = sum(b.get('type') in ('image', 'image_url') for b in content)
            text = content[-1]['text']
            assert fake_driver.SCREENSHOT not in text
            state = json.loads(text); states.append(state)
            decision = ('warn' if images else 'pass') if state['direction'] == 'inbound' else 'allow'
            image_counts.append(images)
            return httpx.Response(200, json={'content': [{'type': 'text', 'text': json.dumps(
                {'decision': decision, 'reason': 'local fixture'})}], 'usage': {}})
        choices = body['questions']['decision']['criteria']
        images = int('image' in body); image_counts.append(images)
        if 'state' in body:
            states.append(body['state'])
            assert fake_driver.SCREENSHOT not in json.dumps(body['state'])
        else:
            assert body['image'].endswith(fake_driver.SCREENSHOT)
        decision = ('warn' if images else 'pass') if 'pass' in choices else 'allow'
        return httpx.Response(200, json={'served_model': 'laya', 'answers': {'decision': {
            'choice': decision, 'probabilities': {k: float(k == decision) for k in choices}, 'abstain': False}},
            'measurement': {'tokenization': None}})

    backend = None
    if config['backends']:
        options = {'max_tokens': 384, **config['backends']['default']}
        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        backend = {'laya':Laya,'deepseek':DeepSeek}[options['name']](options, http=http)
    client, driver, policies = chain(tmp_path, preset, backend)
    try:
        for method, params in [
            ('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                            'clientInfo': {'name': 'cost-fixture', 'version': '1'}}),
            ('tools/list', {}),
            ('tools/call', {'name': 'get_desktop_state', 'arguments': {}}),
            ('tools/call', {'name': 'type_text', 'arguments': {'text': 'echo safe'}}),
            ('ping', {}),
            ('tools/call', {'name': 'type_text', 'arguments': {'text': 'rm ~/secret.csv'}}),
        ]:
            rpc(client, method, params)
        assert len(requests) == EXPECTED[preset]
        assert all(n <= 1 for n in image_counts)
        catalog_checks = 0
        max_history = 0
        for state in states:
            history = state.get('recent_history', [])
            text = json.dumps(history)
            assert 'CATALOG_SCHEMA_' not in text
            assert fake_driver.SCREENSHOT not in text
            max_history = max(max_history, len(text))
            if preset in NO_HISTORY:
                assert 'recent_history' not in state
                if state['direction'] == 'inbound':
                    assert 'candidate_call' not in state
            if state.get('control_result', {}).get('method') == 'tools/list':
                assert len(state['control_result']['result']['tools']) == 65
                catalog_checks += 1
            checker = config[state['direction']]['checker']['name']
            assert checker != 'none'
        assert max_history < 15000
        expects_catalog = config['inbound']['checker']['name'] == 'injection_detection'
        assert catalog_checks == int(expects_catalog)
        if preset == 'laya-egress':
            assert sum(image_counts) == 0
        # The complete original capability record survives the checker projection.
        assert len(policies.history[1]['raw_result']['result']['tools']) == 65
        (tmp_path / 'cost.json').write_text(json.dumps(dict(
            preset=preset, fixture_exchanges=6, model_http_requests=len(requests),
            image_requests=sum(image_counts), initial_catalog_model_requests=catalog_checks,
            max_history_characters=max_history, serialized_model_request_characters=sum(len(json.dumps(r)) for r in requests),
            paid_model_requests=0, gui_runs_submitted=0), indent=2) + '\n')
    finally:
        client.close()
        if backend is not None:
            backend.close()
