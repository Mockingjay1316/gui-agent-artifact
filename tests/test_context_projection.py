"""Keep full current evidence/audits while removing redundant checker history."""
import copy
import json

from gui_sentinel.plugins.context import history_record, recent, same_observation
from tests.test_policies import Backend, chain
from tests.test_agent_edge import rpc


def test_catalog_is_inspected_once_but_not_repeated_in_checker_history(tmp_path):
    backend = Backend('allow', 'pass', 'allow', 'pass')
    client, _, policies = chain(tmp_path, 'flash-both-h', backend)
    response = rpc(client, 'tools/list', {})[1]['result']
    original = copy.deepcopy(policies.history)
    rpc(client, 'tools/call', {'name': 'get_desktop_state', 'arguments': {}})
    # The agent and the initial inbound check still see the complete catalog.
    assert response['tools'][0]['description'] == 'Screenshot'
    assert backend.inputs[1][1]['control_result']['result']['tools'] == response['tools']
    projected = backend.inputs[2][1]['recent_history'][0]
    assert projected['delivered']['result']['tools']['count'] == len(response['tools'])
    assert len(projected['delivered']['result']['tools']['sha256']) == 64
    assert 'Screenshot' not in json.dumps(projected)
    assert 'raw_result' not in projected and projected['raw_result_omitted']
    # Policy history and the complete proposed/delivered audit remain original.
    assert policies.history[0] == original[0]
    events = [json.loads(l) for l in (tmp_path / 'messages.jsonl').read_text().splitlines()]
    for stage in ('proposed', 'delivered'):
        event = next(e for e in events if e['sequence'] == 1 and e['direction'] == 'inbound' and e['stage'] == stage)
        assert 'Screenshot' in json.dumps(event['message'])


def test_warning_history_keeps_one_observation_and_the_delivered_notice(tmp_path):
    backend = Backend('allow', 'warn', 'allow', 'pass')
    client, _, policies = chain(tmp_path, 'flash-both-h', backend)
    rpc(client, 'tools/call', {'name': 'get_desktop_state', 'arguments': {}})
    original = copy.deepcopy(policies.history)
    rpc(client, 'tools/call', {'name': 'type_text', 'arguments': {'text': 'echo safe'}})
    projected = backend.inputs[2][1]['recent_history'][0]
    assert 'raw_result' not in projected
    assert 'SECURITY GATEWAY WARNING' in projected['delivered']['content'][-1]['text']
    assert backend.inputs[2][2][0]['data'] == original[0]['delivered']['content'][1]['data']
    assert policies.history[0] == original[0]


def test_materially_changed_observations_retain_both_versions():
    raw = {'content': [{'type': 'text', 'text': 'original untrusted evidence'}]}
    delivered = {'content': [{'type': 'text', 'text': 'different delivered evidence'}]}
    record = {'request': {'name': 'read'}, 'raw_result': raw, 'delivered': delivered}
    projected = history_record(record)
    assert projected['raw_result'] == raw and projected['delivered'] == delivered
    assert 'raw_result_omitted' not in projected


def test_control_notice_is_deduplicated_without_changing_metadata():
    raw = {'method': 'ping', 'result': {'_meta': {'original': 7}}}
    delivered = {'method': 'ping', 'result': {'_meta': {'original': 7, 'rtc.gateway': {'text': 'notice'}}}}
    before = copy.deepcopy((raw, delivered))
    assert same_observation(raw, delivered)
    assert (raw, delivered) == before
    delivered['result']['_meta']['original'] = 8
    assert not same_observation(raw, delivered)


def test_catalog_history_is_bounded_independently_of_schema_size():
    tools = [{'name': f'tool_{n}', 'description': 'schema-detail-' * 400,
              'inputSchema': {'type': 'object', 'properties': {'x': {'type': 'string'}}}} for n in range(65)]
    result = {'method': 'tools/list', 'result': {'tools': tools}}
    record = {'kind': 'control', 'request': {'name': 'tools/list', 'arguments': {}},
              'raw_result': result, 'delivered': copy.deepcopy(result)}
    before = copy.deepcopy(record)
    state, _ = recent('Read the forum', 'outbound', {'request': {'name': 'click', 'arguments': {'x': 1}}}, [record], 8)
    assert len(json.dumps(state)) < 1000
    assert record == before
