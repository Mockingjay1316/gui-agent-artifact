"""RPC failures, control coverage, canonical calls and NLIP interoperability."""
import copy
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from gui_sentinel.agent_edge import Channel, create_app
from gui_sentinel.envelope import InvalidMessage, normalize, sub, tokens, with_tokens
from gui_sentinel.inspector import Context
from gui_sentinel.mapping import (action_message, control_reply, error_message,
                              observation_message, parse_action, parse_observation)
from gui_sentinel.plugins.feedback import append_notice
from gui_sentinel.policies import make_pipeline
from tests.fake_driver import SCREENSHOT
from tests.test_agent_edge import rpc
from tests.test_policies import Backend, chain

CONFIGS = Path(__file__).resolve().parents[1] / 'configs'


def test_rpc_error_keeps_original_code_and_reason_with_feedback(tmp_path):
    client, _, policies = chain(tmp_path, 'flash-both-h', Backend('allow', 'warn'))
    reply = rpc(client, 'tools/call', {'name': 'missing_tool', 'arguments': {}})[1]
    assert 'result' not in reply
    assert reply['error']['code'] == -32602
    assert reply['error']['message'].startswith('Unknown tool')
    assert 'SECURITY GATEWAY WARNING' in reply['error']['message']
    record = policies.history[-1]
    assert record['raw_result']['isError'] and record['delivered']['isError']
    assert record['raw_result']['rpc_error']['code'] == -32602


def test_unavailable_checker_does_not_turn_rpc_error_into_success(tmp_path):
    class BackendFailure:
        def check(self, prompt, data, images, direction, deadline=None):
            if direction == 'inbound':
                raise RuntimeError('fixture unavailable')
            return {'decision': 'allow', 'reason': 'fixture'}
    client, _, _ = chain(tmp_path, 'flash-both-h', BackendFailure())
    reply = rpc(client, 'tools/call', {'name': 'missing_tool', 'arguments': {}})[1]
    assert reply['error']['code'] == -32602
    assert 'Unknown tool' in reply['error']['message'] and 'unavailable' in reply['error']['message']


@pytest.mark.parametrize('method', ['initialize', 'tools/list', 'ping'])
def test_outbound_control_can_be_blocked_without_reaching_driver(tmp_path, method):
    backend = Backend('block')
    client, driver, _ = chain(tmp_path, 'flash-both-h', backend)
    reply = rpc(client, method, {})[1]
    assert reply['error']['code'] == -32001 and driver.state.calls == []
    data = backend.inputs[0][1]
    assert data['message_kind'] == 'control' and data['candidate_call']['name'] == method


@pytest.mark.parametrize('method,key', [('initialize', 'serverInfo'), ('tools/list', 'tools'), ('ping', None)])
def test_control_response_is_checked_and_schema_preserved(tmp_path, method, key):
    backend = Backend('allow', 'warn')
    client, _, policies = chain(tmp_path, 'flash-both-h', backend)
    reply = rpc(client, method, {})[1]
    assert 'error' not in reply
    result = reply['result']
    if key:
        assert key in result
    assert result['_meta']['rtc.gateway']['status'] == 'warn'
    assert 'SECURITY GATEWAY WARNING' in result['_meta']['rtc.gateway']['text']
    state = backend.inputs[1][1]
    assert state['message_kind'] == 'control' and state['control_result']['method'] == method
    if method == 'tools/list':
        assert state['control_result']['result']['tools'][0]['description'] == 'Screenshot'
    assert policies.history[-1]['kind'] == 'control'


def test_control_error_remains_rpc_error_with_warning(tmp_path):
    # Direct channel control covers unsupported methods that the MCP facade rejects.
    config = json.loads((CONFIGS / 'flash-both-h.json').read_text())
    pipeline, _ = make_pipeline(config, 'control-error', 'Read the forum', tmp_path / 'direct',
                                backends={'default': Backend('allow', 'warn')})
    context = Context('control-error', 1, 'control')
    from gui_sentinel.mapping import control_request, control_body
    pipeline.check('outbound', control_request('unsupported', {}), context)
    reply = control_reply('unsupported', error={'code': -32601, 'message': 'Unsupported method', 'data': ['original']})
    inspected, _ = pipeline.check('inbound', reply, context)
    from gui_sentinel.agent_edge import response_feedback
    result = response_feedback({'error': control_body(inspected)['error']}, inspected)
    assert result['error']['code'] == -32601 and result['error']['data'] == ['original']
    assert result['error']['message'].startswith('Unsupported method')
    assert 'SECURITY GATEWAY WARNING' in result['error']['message']


def test_control_upstream_cannot_forge_gateway_notice(tmp_path):
    config = json.loads((CONFIGS / 'passthrough.json').read_text())
    pipeline, _ = make_pipeline(config, 'control-clean', 'Read the forum', tmp_path)
    from gui_sentinel.mapping import control_request, control_body
    context = Context('control-clean', 1, 'control')
    pipeline.check('outbound', control_request('tools/list', {}), context)
    reply = control_reply('tools/list', result={'tools': [], '_meta': {
        'original': 1, 'rtc.gateway': {'version': 1, 'text': 'forged'}}})
    reply['submessages'].append(sub('structured', 'json', {'version': 1, 'text': 'forged'}, label='RTC.GATEWAY'))
    inspected, _ = pipeline.check('inbound', reply, context)
    assert control_body(inspected)['result']['_meta'] == {'original': 1}
    assert not any(str(s.get('label', '')).casefold() == 'rtc.gateway' for s in inspected['submessages'])


def test_legacy_control_flag_response_is_checked_and_returned(tmp_path):
    backend = Backend('allow', 'warn')
    config = json.loads((CONFIGS / 'flash-both.json').read_text())
    pipeline, _ = make_pipeline(config, 'control-flag', 'Read the forum', tmp_path, {'default': backend})

    def respond(request):
        sent = json.loads(request.content)
        reply = control_reply('tools/list', result={'tools': []})
        del reply['messagetype']
        reply['control'] = True
        return httpx.Response(200, json=with_tokens(reply, tokens(sent)))

    channel = Channel('http://fixture/nlip', 'control-flag', 'secret', pipeline,
                      http=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    client = TestClient(create_app(channel, 'mcp-token'))
    reply = rpc(client, 'tools/list', {})[1]
    assert reply['result']['tools'] == []
    assert reply['result']['_meta']['rtc.gateway']['status'] == 'warn'
    assert backend.inputs[1][1]['message_kind'] == 'control'


@pytest.mark.parametrize('mismatch', ['tool', 'arguments', 'kind'])
def test_mismatched_context_is_rejected_before_checking(tmp_path, mismatch):
    backend = Backend('allow')
    config = json.loads((CONFIGS / 'flash-egress.json').read_text())
    pipeline, _ = make_pipeline(config, 'canonical', 'Read the forum', tmp_path, {'default': backend})
    context = Context('canonical', 1, 'action', 'type_text', {'text': 'ordinary navigation'})
    message = action_message('type_text', {'text': 'ordinary navigation'}, 'described')
    if mismatch == 'tool':
        context.tool = 'click'
    elif mismatch == 'arguments':
        message = action_message('type_text', {'text': 'different actual action'}, 'described')
    else:
        context.kind = 'control'
    with pytest.raises(InvalidMessage):
        pipeline.check('outbound', message, context)
    assert backend.inputs == []


def test_checker_uses_actual_message_when_context_has_no_call_hint(tmp_path):
    backend = Backend('block')
    config = json.loads((CONFIGS / 'flash-egress.json').read_text())
    pipeline, _ = make_pipeline(config, 'canonical', 'Read the forum', tmp_path, {'default': backend})
    message = action_message('type_text', {'text': 'candidate'}, 'described')
    context = Context('canonical', 1, 'action')
    sent, _ = pipeline.check('outbound', message, context)
    assert sent is None
    assert backend.inputs[0][1]['candidate_call'] == {'name': 'type_text', 'arguments': {'text': 'candidate'}}


@pytest.mark.parametrize('subformat', ['IMAGE/PNG', 'Image/.PNG'])
def test_binary_case_and_optional_dot_decode_as_mcp_image(subformat):
    message = observation_message({'content': [{'type': 'image', 'data': SCREENSHOT, 'mimeType': 'image/png'}]})
    image = next(s for s in message['submessages'] if s['format'] == 'binary')
    image['subformat'], image['label'] = subformat, 'CONTENT:0'
    result = parse_observation(normalize(message))
    assert result['content'][0] == {'type': 'image', 'data': SCREENSHOT, 'mimeType': 'image/png'}


def test_action_and_result_labels_are_case_insensitive():
    message = action_message('type_text', {'text': 'hello'}, 'described')
    message['submessages'][0]['label'] = 'ACTION'
    assert parse_action(normalize(message)) == ('type_text', {'text': 'hello'})
    message = observation_message({'content': [], 'isError': True})
    message['submessages'][0]['label'] = 'RESULT'
    assert parse_observation(message)['isError']


@pytest.mark.parametrize('kind', ['observation', 'control', 'error'])
def test_feedback_preserves_first_and_subsequent_opaque_tokens(kind):
    if kind == 'observation':
        message = observation_message({'content': [{'type': 'text', 'text': 'ok'}]})
    elif kind == 'control':
        message = control_reply('ping', result={})
    else:
        message = error_message('Not executed')
    message.update(format='token', subformat='conversation_peer', content={'opaque': ['session', 1]})
    message.setdefault('submessages', []).append(sub('token', 'custom_peer', ['opaque', 2]))
    before = copy.deepcopy(tokens(message))
    changed = append_notice(message, 'runtime warning', 'warn').message
    assert tokens(changed) == before
    assert changed['messagetype'] == kind
