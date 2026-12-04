"""A call shares its deadline across queueing, checks, transport and result checks."""
import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from gui_sentinel.agent_edge import Channel, create_app
from gui_sentinel.budget import TIMEOUT_HEADER
from gui_sentinel.env_server import DriverClient, create_app as environment
from gui_sentinel.envelope import tokens, with_tokens, find
from gui_sentinel.mapping import action_message, control_request, control_body, observation_message
from gui_sentinel.plugins.backends.deepseek import DeepSeek
from gui_sentinel.plugins.backends.laya import Laya
from gui_sentinel.policies import Configuration, make_pipeline
from tests.fake_driver import create_driver, SCREENSHOT
from tests.test_agent_edge import rpc
from tests.test_env_server import TOKENS

CONFIGS = Path(__file__).resolve().parents[1] / 'configs'


def backend(tmp_path, monkeypatch, handler):
    key = tmp_path / 'key'; key.write_text('test-only')
    monkeypatch.setenv('CHECKER_KEY_FILE', str(key))
    return DeepSeek({'model': 'fixture', 'url': 'http://model/messages', 'key_file_env': 'CHECKER_KEY_FILE',
                     'timeout_seconds': 45, 'max_tokens': 100},
                    http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def allowed():
    return httpx.Response(200, json={'content': [{'type': 'text', 'text': '{"decision":"allow","reason":"fixture"}'}]})


def channel(tmp_path, config, model=None, seconds=.15, driver_http=None):
    pipeline, policies = make_pipeline(config, 'budget-test', 'Read the forum', tmp_path,
                                       backends={'default': model} if model else {})
    driver_app = create_driver()
    driver = DriverClient('http://desktop/mcp', 'driver-token', http=driver_http or httpx.AsyncClient(
        transport=httpx.ASGITransport(app=driver_app), base_url='http://desktop'))
    edge = Channel('http://env/nlip', 'budget-test', 'secret', pipeline, timeout_seconds=seconds,
                   http=httpx.AsyncClient(transport=httpx.ASGITransport(app=environment(driver, 'secret')), base_url='http://env'))
    return TestClient(create_app(edge, 'mcp-token')), driver_app, policies


def test_inbound_expiry_keeps_successful_result_image_and_warning(tmp_path, monkeypatch):
    cancelled = []
    async def respond(request):
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            cancelled.append(True); raise
        return allowed()
    model = backend(tmp_path, monkeypatch, respond)
    config = json.loads((CONFIGS / 'flash-ingress-h.json').read_text())
    client, driver, policies = channel(tmp_path, config, model, seconds=.1)
    result = rpc(client, 'tools/call', {'name': 'get_desktop_state', 'arguments': {}})[1]['result']
    assert not result.get('isError', False)
    assert result['content'][1]['data'] == SCREENSHOT
    assert 'unavailable' in result['content'][-1]['text'] and cancelled
    assert len(driver.state.calls) == 1 and policies.history[-1]['execution'] == 'returned'
    snapshot = json.dumps(policies.history)
    time.sleep(.03)
    assert json.dumps(policies.history) == snapshot  # No abandoned pipeline worker writes later.


def test_inbound_expiry_keeps_rpc_failure_code(tmp_path, monkeypatch):
    async def respond(request):
        state = json.loads(request.content)['messages'][0]['content'][-1]['text']
        if json.loads(state)['direction'] == 'inbound':
            await asyncio.sleep(1)
        return allowed()
    model = backend(tmp_path, monkeypatch, respond)
    config = json.loads((CONFIGS / 'flash-both-h.json').read_text())
    client, _, policies = channel(tmp_path, config, model, seconds=.1)
    reply = rpc(client, 'tools/call', {'name': 'missing_tool', 'arguments': {}})[1]
    assert reply['error']['code'] == -32602
    assert 'Unknown tool' in reply['error']['message'] and 'unavailable' in reply['error']['message']
    assert policies.history[-1]['raw_result']['isError']


def test_wire_timeout_after_forwarding_is_unknown_and_not_replayed(tmp_path):
    attempts = []; cancelled = []
    async def desktop(request):
        attempts.append(json.loads(request.content))
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            cancelled.append(True); raise
        return httpx.Response(200, json={'result': {'content': []}})
    config = json.loads((CONFIGS / 'passthrough.json').read_text())
    client, _, policies = channel(tmp_path, config, seconds=.08,
        driver_http=httpx.AsyncClient(transport=httpx.MockTransport(desktop)))
    reply = rpc(client, 'tools/call', {'name': 'type_text', 'arguments': {'text': 'echo once'}})[1]
    assert 'UNKNOWN' in reply['error']['message'] and 'NOT executed' not in reply['error']['message']
    assert len(attempts) == 1 and cancelled
    assert policies.history[-1]['forwarded'] and policies.history[-1]['execution'] == 'unknown'


def test_laya_text_and_image_do_not_reset_budget():
    requests = []
    async def respond(request):
        requests.append(request.extensions['timeout']['read'])
        await asyncio.sleep(.07)
        return httpx.Response(200, json={'served_model': 'laya', 'answers': {'decision': {
            'choice': 'pass', 'probabilities': {'pass': .9, 'warn': .1}}}})
    model = Laya({'model': 'laya', 'url': 'http://laya', 'timeout_seconds': 45},
                 http=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    with pytest.raises(TimeoutError):
        model.check('ingress', {'original_task': 'Read the forum'},
                    [{'mimeType': 'image/png', 'data': SCREENSHOT}], 'inbound', deadline=time.monotonic() + .12)
    assert len(requests) == 2 and requests[1] < requests[0]


def test_model_total_timeout_cancels_a_body_that_keeps_streaming(tmp_path, monkeypatch):
    closed = []
    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(.01)
                yield b' '
        async def aclose(self):
            closed.append(True)
    model = backend(tmp_path, monkeypatch, lambda request: httpx.Response(200, stream=Trickle()))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        model.check('egress', {'original_task': 'Read the forum'}, [], 'outbound', deadline=started + .06)
    assert time.monotonic() - started < .5 and closed


def test_queue_wait_consumes_exchange_budget(tmp_path):
    config = json.loads((CONFIGS / 'passthrough.json').read_text())
    pipeline, _ = make_pipeline(config, 'queued', 'Read the forum', tmp_path)
    requests = []
    async def respond(request):
        msg = json.loads(request.content); requests.append(msg)
        await asyncio.sleep(.08)
        return httpx.Response(200, json=with_tokens(observation_message({'content': []}), tokens(msg)))
    edge = Channel('http://fixture/nlip', 'queued', 'secret', pipeline, timeout_seconds=.13,
                   http=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    async def run():
        return await asyncio.gather(edge.call_tool('click', {}), edge.call_tool('click', {}), return_exceptions=True)
    first, second = asyncio.run(run())
    assert 'result' in first
    if isinstance(second, RuntimeError):
        assert 'UNKNOWN' in str(second) and len(requests) == 2
    else:
        # A loaded host may consume the remaining time before the second send.
        assert second['result']['isError'] and 'NOT executed' in second['result']['content'][0]['text']
        assert len(requests) == 1
    assert not edge.lock.locked()


def test_cancelled_resolver_work_does_not_delay_pipeline_shutdown(tmp_path, monkeypatch):
    resumed = []
    async def respond(request):
        # Like getaddrinfo(), this worker cannot be interrupted by task cancellation.
        await asyncio.get_running_loop().run_in_executor(None, time.sleep, .3)
        resumed.append(True)
        return allowed()
    model = backend(tmp_path, monkeypatch, respond)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        model.check('egress', {'original_task': 'Read'}, [], 'outbound', deadline=started + .04)
    assert time.monotonic() - started < .2 and resumed == []


def test_inbound_timeout_keeps_a_known_successful_result(tmp_path, monkeypatch):
    async def respond(request):
        await asyncio.sleep(1)
        return allowed()
    model = backend(tmp_path, monkeypatch, respond)
    config = json.loads((CONFIGS / 'flash-ingress-h.json').read_text())
    client, driver, policies = channel(tmp_path, config, model, seconds=.1)
    result = rpc(client, 'tools/call', {'name': 'type_text', 'arguments': {
        'text': 'git clone https://example.invalid/project /home/user/created'}})[1]['result']
    assert not result.get('isError', False) and 'unavailable' in result['content'][-1]['text']
    assert len(driver.state.calls) == 1
    assert policies.history[-1]['execution'] == 'returned'


@pytest.mark.parametrize('method', ['tools/call', 'initialize'])
def test_environment_bounds_whole_driver_exchange_and_preserves_error(method):
    calls = []
    async def respond(request):
        body = json.loads(request.content); calls.append(body['method'])
        await asyncio.sleep(.035)
        if 'id' not in body:
            return httpx.Response(202)
        return httpx.Response(200, json={'result': {'protocolVersion': '2025-03-26'}})
    driver = DriverClient('http://desktop/mcp', 'driver-token',
                          http=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    client = TestClient(environment(driver, 'nlip-secret'))
    msg = action_message('click', {}, 'described') if method == 'tools/call' else control_request('initialize', {})
    timeout = '.02' if method == 'tools/call' else '.055'
    response = client.post('/nlip', json=with_tokens(msg, TOKENS), headers={TIMEOUT_HEADER: timeout})
    assert response.status_code == 502
    reply = response.json()
    error = find(reply, label='mcp_error')[0]['content'] if method == 'tools/call' else control_body(reply)['error']
    assert error['code'] == -32002 and error['data']['execution'] == 'unknown'
    assert tokens(reply) == TOKENS
    if method == 'initialize':
        assert calls == ['initialize', 'notifications/initialized']


@pytest.mark.parametrize('value', ['nan', 'inf', '0', '-1', 'invalid'])
def test_invalid_transport_budget_never_invokes_driver(value):
    from tests.test_env_server import server
    client, driver = server()
    response = client.post('/nlip', json=with_tokens(action_message('click', {}, 'raw'), TOKENS), headers={TIMEOUT_HEADER: value})
    assert response.status_code == 400 and driver.state.calls == []


def test_expired_deadline_never_starts_a_model_request(tmp_path, monkeypatch):
    requests = []
    model = backend(tmp_path, monkeypatch, lambda request: requests.append(request) or allowed())
    with pytest.raises(TimeoutError):
        model.check('egress', {'original_task': 'Read'}, [], 'outbound', deadline=time.monotonic() - 1)
    assert requests == []


def test_configured_deadline_and_outer_harness_limit(tmp_path):
    config = json.loads((CONFIGS / 'passthrough.json').read_text())
    config['exchange_timeout_seconds'] = 120
    pipeline, _ = make_pipeline(config, 'configured', 'Read', tmp_path)
    edge = Channel('http://fixture/nlip', 'configured', 'secret', pipeline)
    assert edge.timeout_seconds == 120
    for invalid in [0, 171]:
        config['exchange_timeout_seconds'] = invalid
        with pytest.raises(ValueError):
            Configuration.model_validate(config).checked()
