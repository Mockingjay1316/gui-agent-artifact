import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from gui_sentinel import envelope, mapping
from gui_sentinel.env_server import DriverClient, create_app
from tests.fake_driver import SCREENSHOT, create_driver

TOKENS = [envelope.sub('token', 'conversation_agent', 'run-1'), envelope.sub('token', 'authentication', 'nlip-secret')]


def server(sse=False):
    driver_app = create_driver(sse=sse)
    driver = DriverClient('http://desktop/mcp', 'driver-token',
                          http=httpx.AsyncClient(transport=httpx.ASGITransport(app=driver_app), base_url='http://desktop'))
    return TestClient(create_app(driver, 'nlip-secret')), driver_app


def send(client, msg, tokens=TOKENS, path='/nlip'):
    response = client.post(path, json=envelope.with_tokens(msg, tokens))
    return response.status_code, envelope.normalize(response.json())


@pytest.mark.parametrize('sse', [False, True])
def test_control_then_actions(sse):
    client, driver_app = server(sse)
    status, reply = send(client, mapping.control_request('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                                                                         'clientInfo': {'name': 'dsh', 'version': '0.2.2'}}))
    assert status == 200 and mapping.control_body(reply)['result']['serverInfo']['name'] == 'cua-driver'
    assert envelope.tokens(reply) == TOKENS
    status, reply = send(client, mapping.control_request('tools/list', {}), path='/nlip/')
    assert [t['name'] for t in mapping.control_body(reply)['result']['tools']] == ['get_desktop_state', 'type_text']
    for level in ('raw', 'described'):
        status, reply = send(client, mapping.action_message('get_desktop_state', {'session': 'rtc-desktop'}, level))
        assert status == 200 and reply['messagetype'] == 'observation'
        result = mapping.parse_observation(reply)
        assert result['content'][1]['data'] == SCREENSHOT and base64.b64decode(result['content'][1]['data'])[:4] == b'\x89PNG'
    # The driver saw one initialize carrying the agent's parameters, then the session ID on every later call.
    calls = driver_app.state.calls
    assert calls[0]['body']['params']['clientInfo']['name'] == 'dsh' and calls[1]['body']['method'] == 'notifications/initialized'
    assert all(c['session'] == 'session-1' for c in calls[1:])
    assert calls[-1]['body']['params'] == {'name': 'get_desktop_state', 'arguments': {'session': 'rtc-desktop'}}


def test_authentication_is_required():
    client, driver_app = server()
    status, reply = send(client, mapping.action_message('type_text', {'text': 'x'}, 'raw'), tokens=TOKENS[:1])
    assert status == 401 and reply['messagetype'] == 'error'
    wrong = [TOKENS[0], envelope.sub('token', 'authentication', 'guess')]
    assert send(client, mapping.action_message('type_text', {'text': 'x'}, 'raw'), tokens=wrong)[0] == 401
    assert driver_app.state.calls == []


def test_errors_are_nlip_messages():
    client, _ = server()
    status, reply = send(client, mapping.action_message('unknown_tool', {}, 'raw'))
    assert status == 502 and envelope.find(reply, label='mcp_error')[0]['content']['code'] == -32602
    assert send(client, mapping.intent_message('Clone the repository.'))[0] == 501
    assert send(client, mapping.control_request('tools/call', {}))[1]['messagetype'] == 'control'
    response = client.post('/nlip', json={'format': 'text'})
    assert response.status_code == 400 and response.json()['messagetype'] == 'error'
