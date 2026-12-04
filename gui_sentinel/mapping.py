"""Mapping between the desktop's MCP traffic and NLIP messages.

Actions travel at one of three levels (see DESIGN.md): `raw` puts the tool call in the first
submessage; `described` puts a plain-English sentence first and the tool call in a submessage
labeled `action`; `intent` carries only an English command for an executor agent. Observations
carry the MCP result's content blocks as ordered submessages labeled `content:<index>` (images as
Base64 `binary` submessages, unchanged) plus a `result` submessage with the remaining fields, so
the result can be rebuilt exactly. MCP lifecycle requests (initialize, tools/list) travel as
control messages.
"""
import copy

from .describe import describe_action, describe_result
from .envelope import InvalidMessage, find, message, sub

LEVELS = ('raw', 'described', 'intent')


def action_message(tool, arguments, level):
    call = {'tool': tool, 'arguments': arguments}
    if level == 'raw':
        return message('structured', 'json', call, messagetype='action')
    if level == 'described':
        return message('text', 'english', describe_action(tool, arguments), messagetype='action',
                       submessages=[sub('structured', 'json', call, label='action')])
    raise ValueError(f'Tool calls travel as raw or described actions, not {level}')


def intent_message(command):
    return message('text', 'english', command, messagetype='intent')


def parse_action(msg):
    """(tool, arguments) from a raw or described action message."""
    if msg['format'] == 'structured' and msg['subformat'].lower() == 'json':
        call = msg['content']
    else:
        labeled = find(msg, label='action', format='structured', subformat='json')
        if not labeled:
            raise InvalidMessage('Described action has no structured action submessage')
        call = labeled[0]['content']
    if not isinstance(call, dict) or not isinstance(call.get('tool'), str) or not isinstance(call.get('arguments', {}), dict):
        raise InvalidMessage('Action must be {"tool": <name>, "arguments": {...}}')
    return call['tool'], call.get('arguments', {})


def observation_message(result):
    """An MCP CallToolResult as an NLIP observation."""
    items = []
    for index, block in enumerate(result.get('content', [])):
        label = f'content:{index}'
        if block.get('type') == 'text' and set(block) <= {'type', 'text'}:
            items.append(sub('text', 'english', block['text'], label=label))
        elif block.get('type') in ('image', 'audio') and set(block) <= {'type', 'data', 'mimeType'}:
            items.append(sub('binary', block['mimeType'], block['data'], label=label))
        else:
            items.append(sub('structured', 'json', block, label=label))
    rest = {key: value for key, value in result.items() if key != 'content'}
    items.append(sub('structured', 'json', rest, label='result'))
    return message('text', 'english', describe_result(result), messagetype='observation', submessages=items)


def parse_observation(msg):
    """The tool result, or an explicit error projection for checker context."""
    if (msg.get('messagetype') or '').casefold() == 'error':
        result = {'content': [{'type': 'text', 'text': str(msg['content'])}], 'isError': True}
        error = find(msg, label='mcp_error', format='structured', subformat='json')
        if error:
            result['rpc_error'] = copy.deepcopy(error[0]['content'])
        return result
    blocks = []
    for item in msg.get('submessages', []):
        label = (item.get('label') or '').casefold()
        if not label.startswith('content:'):
            continue
        index = int(label.split(':', 1)[1])
        if item['format'] == 'text':
            block = {'type': 'text', 'text': item['content']}
        elif item['format'] == 'binary':
            kind, encoding = item['subformat'].lower().split('/', 1)
            block = {'type': kind, 'data': item['content'], 'mimeType': kind + '/' + encoding.lstrip('.')}
        else:
            block = item['content']
        blocks.append((index, block))
    result = {'content': [block for _, block in sorted(blocks, key=lambda pair: pair[0])]}
    rest = find(msg, label='result', format='structured')
    if rest:
        result.update(rest[0]['content'])
    return result


def control_request(method, params):
    return message('text', 'english', f'MCP {method} request for the desktop.', messagetype='control',
                   submessages=[sub('structured', 'json', {'method': method, 'params': params}, label='mcp')])


def control_reply(method, *, result=None, error=None):
    body = {'method': method, **({'error': error} if error is not None else {'result': result})}
    return message('text', 'english', f'MCP {method} {"error" if error is not None else "result"} from the desktop.',
                   messagetype='control', submessages=[sub('structured', 'json', body, label='mcp')])


def control_body(msg):
    labeled = find(msg, label='mcp', format='structured')
    if not labeled or not isinstance(labeled[0]['content'], dict):
        raise InvalidMessage('Control message has no mcp submessage')
    return labeled[0]['content']


def error_message(text):
    return message('text', 'english', text, messagetype='error')
