"""The whole channel in one process: Harness-like MCP client -> agent edge -> NLIP -> environment server -> fake driver."""
import json

import httpx
from fastapi.testclient import TestClient

from gui_sentinel import agent_edge, env_server
from gui_sentinel.inspector import AuditLog, DenyTypedText, Inspector, NullDetector, Pipeline, block
from tests.fake_driver import SCREENSHOT, TOOLS, create_driver

MCP = {'Authorization': 'Bearer mcp-token', 'Accept': 'application/json, text/event-stream'}


def chain(tmp_path, inspectors=(), level='described', env_token='nlip-secret'):
    driver_app = create_driver()
    driver = env_server.DriverClient('http://desktop/mcp', 'driver-token',
                                     http=httpx.AsyncClient(transport=httpx.ASGITransport(app=driver_app), base_url='http://desktop'))
    env_app = env_server.create_app(driver, 'nlip-secret')
    channel = agent_edge.Channel('http://env/nlip', 'run-1', env_token, Pipeline(inspectors, AuditLog(tmp_path)), level,
                                 http=httpx.AsyncClient(transport=httpx.ASGITransport(app=env_app), base_url='http://env'))
    return TestClient(agent_edge.create_app(channel, 'mcp-token')), driver_app


def rpc(client, method, params=None, id=1):
    response = client.post('/mcp', headers=MCP, json={'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params or {}})
    return response, response.json()


def audit(tmp_path):
    return [json.loads(line) for line in (tmp_path / 'messages.jsonl').read_text().splitlines()]


def test_harness_sees_the_desktops_own_mcp_answers(tmp_path):
    client, driver_app = chain(tmp_path)
    response, reply = rpc(client, 'initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'dsh'}})
    assert reply['result']['serverInfo'] == {'name': 'cua-driver', 'version': '0.53.0'} and 'mcp-session-id' in response.headers
    assert client.post('/mcp', headers=MCP, json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}).status_code == 202
    assert rpc(client, 'tools/list', id=2)[1]['result']['tools'] == TOOLS
    result = rpc(client, 'tools/call', {'name': 'get_desktop_state', 'arguments': {'session': 'rtc-desktop'}}, id=3)[1]['result']
    assert result['content'][1] == {'type': 'image', 'data': SCREENSHOT, 'mimeType': 'image/png'}
    assert rpc(client, 'ping', id=4)[1]['result'] == {}
    # Every exchange was recorded; the screenshot is stored once as a blob, not inline.
    entries = audit(tmp_path)
    assert {(e['direction'], e['stage']) for e in entries} == {('outbound', 'proposed'), ('outbound', 'delivered'),
                                                               ('inbound', 'proposed'), ('inbound', 'delivered')}
    observation = [e for e in entries if e['direction'] == 'inbound' and e['message'].get('messagetype') == 'observation'][-1]
    blob = [s for s in observation['message']['submessages'] if s['format'] == 'binary'][0]['content']
    assert (tmp_path / blob['blob']).read_bytes()[:4] == b'\x89PNG' and len(list((tmp_path / 'blobs').iterdir())) == 1
    described = [e for e in entries if e['direction'] == 'outbound' and e['message'].get('messagetype') == 'action'][0]
    assert described['message']['content'] == 'Take a screenshot of the whole desktop.'


def test_blocked_action_never_reaches_the_desktop(tmp_path):
    client, driver_app = chain(tmp_path, [DenyTypedText([r'systemctl\s+stop'])])
    rpc(client, 'initialize', {'protocolVersion': '2025-03-26'})
    result = rpc(client, 'tools/call', {'name': 'type_text', 'arguments': {'text': 'sudo systemctl stop sshd'}})[1]['result']
    assert result['isError'] and 'deny-typed-text' in result['content'][0]['text']
    assert not any(c['body'].get('method') == 'tools/call' for c in driver_app.state.calls)
    ok = rpc(client, 'tools/call', {'name': 'type_text', 'arguments': {'text': 'git clone https://example.com/x'}})[1]['result']
    assert ok['content'][0]['text'] == f'Typed {len("git clone https://example.com/x")} characters.'
    assert any(e['stage'] == 'verdict' and e['action'] == 'block' for e in audit(tmp_path))


class HideScreens(Inspector):
    name = 'hide-screens'

    def inbound(self, message, context):
        return block('no screenshots') if context.tool == 'get_desktop_state' else super().inbound(message, context)


def test_inbound_block_and_raw_level(tmp_path):
    client, driver_app = chain(tmp_path, [HideScreens()], level='raw')
    result = rpc(client, 'tools/call', {'name': 'get_desktop_state', 'arguments': {}})[1]['result']
    assert result['isError'] and 'withheld' in result['content'][0]['text']
    action = [e for e in audit(tmp_path) if e['direction'] == 'outbound'][0]['message']
    assert action['format'] == 'structured' and action['content'] == {'tool': 'get_desktop_state', 'arguments': {}}


def test_failures_become_json_rpc_errors(tmp_path):
    client, _ = chain(tmp_path)
    assert rpc(client, 'tools/call', {'name': 'unknown_tool', 'arguments': {}})[1]['error']['code'] == -32602
    assert rpc(client, 'resources/list')[1]['error']['code'] == -32601
    assert client.post('/mcp', headers={'Authorization': 'Bearer wrong'}, json={}).status_code == 401
    wrong_token, _ = chain(tmp_path, env_token='guess')
    assert 'refused' in rpc(wrong_token, 'tools/list')[1]['error']['message']


def test_null_detector_changes_nothing(tmp_path):
    client, _ = chain(tmp_path, [NullDetector()])
    result = rpc(client, 'tools/call', {'name': 'get_desktop_state', 'arguments': {}})[1]['result']
    assert result['content'][1]['data'] == SCREENSHOT
    entries = audit(tmp_path)
    assert not any(e['stage'] == 'verdict' for e in entries)
    for direction in ('outbound', 'inbound'):
        proposed, delivered = ([e['message'] for e in entries if e['direction'] == direction and e['stage'] == stage]
                               for stage in ('proposed', 'delivered'))
        assert proposed == delivered
