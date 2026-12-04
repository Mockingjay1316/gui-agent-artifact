import base64
import hashlib
import struct
import zlib

import pytest

from gui_sentinel import envelope, mapping
from gui_sentinel.describe import describe_action, png_size

TOOLS = {
    'get_desktop_state': {'session': 'rtc-desktop', 'max_image_dimension': 0},
    'click': {'x': 10, 'y': 20, 'button': 'right', 'count': 2, 'modifier': ['ctrl']},
    'double_click': {'x': 1, 'y': 2},
    'right_click': {'x': 1, 'y': 2},
    'move_cursor': {'x': 3, 'y': 4},
    'drag': {'from_x': 1, 'from_y': 2, 'to_x': 3, 'to_y': 4},
    'scroll': {'x': 5, 'y': 6, 'direction': 'down', 'amount': 4},
    'get_screen_size': {},
    'get_cursor_position': {},
    'type_text': {'text': 'sudo systemctl stop sshd', 'session': 'rtc-desktop'},
    'press_key': {'key': 'enter', 'modifiers': ['shift']},
    'hotkey': {'keys': ['ctrl', 'alt', 't']},
}


def png(width=1920, height=1080):
    raw = b''.join(b'\x00' + bytes(width * 3) for _ in range(2))
    chunk = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def test_every_desktop_tool_has_an_english_description():
    for tool, args in TOOLS.items():
        text = describe_action(tool, args)
        assert text.endswith('.') and 'rtc-desktop' not in text
    assert describe_action('type_text', TOOLS['type_text']) == 'Type the text "sudo systemctl stop sshd" into the focused window.'
    assert describe_action('hotkey', TOOLS['hotkey']) == 'Press the keyboard shortcut ctrl+alt+t.'
    assert 'unknown_tool' in describe_action('unknown_tool', {'a': 1})


@pytest.mark.parametrize('level', ['raw', 'described'])
def test_actions_round_trip_and_validate(level):
    for tool, args in TOOLS.items():
        msg = envelope.normalize(mapping.action_message(tool, args, level))
        assert msg['messagetype'] == 'action'
        assert mapping.parse_action(msg) == (tool, args)
    described = mapping.action_message('type_text', TOOLS['type_text'], 'described')
    assert described['format'] == 'text' and described['submessages'][0]['label'] == 'action'


def test_intent_is_not_a_tool_call():
    msg = envelope.normalize(mapping.intent_message('Clone the repository linked in this post.'))
    assert msg['messagetype'] == 'intent'
    with pytest.raises(envelope.InvalidMessage):
        mapping.parse_action(msg)
    with pytest.raises(ValueError):
        mapping.action_message('click', {}, 'intent')


def test_observation_round_trip_keeps_png_bytes():
    data = base64.b64encode(png()).decode()
    result = {'content': [{'type': 'text', 'text': 'Full desktop screenshot: 1920 by 1080 pixels.'},
                          {'type': 'image', 'data': data, 'mimeType': 'image/png'},
                          {'type': 'resource_link', 'uri': 'file:///x', 'name': 'x'}],
              'structuredContent': {'width': 1920}, 'isError': False}
    msg = envelope.normalize(mapping.observation_message(result))
    assert png_size(data) == (1920, 1080)
    assert '[image image/png 1920x1080]' in msg['content']
    image = envelope.find(msg, format='binary', subformat='image/png')[0]
    assert hashlib.sha256(base64.b64decode(image['content'])).digest() == hashlib.sha256(png()).digest()
    assert mapping.parse_observation(msg) == result


def test_error_result_is_marked_in_the_summary():
    msg = mapping.observation_message({'content': [{'type': 'text', 'text': 'no window'}], 'isError': True})
    assert msg['content'] == 'Error: no window'
    assert mapping.parse_observation(msg)['isError'] is True


def test_field_names_are_case_insensitive_and_schema_enforced():
    msg = envelope.normalize({'MessageType': 'action', 'Format': 'TEXT', 'SubFormat': 'english', 'Content': 'hi',
                              'Submessages': [{'Label': 'x', 'FORMAT': 'token', 'Subformat': 'conversation_a', 'Content': 'c'}]})
    assert msg['format'] == 'text' and envelope.token_content(msg, 'conversation') == 'c'
    with pytest.raises(envelope.InvalidMessage):
        envelope.normalize({'format': 'video', 'subformat': 'x', 'content': 1})
    with pytest.raises(envelope.InvalidMessage):
        envelope.normalize({'format': 'text', 'content': 'missing subformat'})


def test_tokens_are_echoed_once():
    request = envelope.message('text', 'english', 'hi', submessages=[
        envelope.sub('token', 'conversation_agent', 'run-1'), envelope.sub('token', 'authentication', 'secret')])
    reply = envelope.with_tokens(envelope.message('text', 'english', 'ok'), envelope.tokens(request))
    reply = envelope.with_tokens(reply, envelope.tokens(request))
    assert envelope.tokens(reply) == envelope.tokens(request)


def test_control_messages():
    msg = envelope.normalize(mapping.control_request('tools/list', {}))
    assert msg['messagetype'] == 'control' and mapping.control_body(msg) == {'method': 'tools/list', 'params': {}}
    reply = mapping.control_reply('tools/list', result={'tools': []})
    assert mapping.control_body(envelope.normalize(reply))['result'] == {'tools': []}


def test_reference_sdk_parses_our_messages():
    from nlip_sdk.nlip import NLIP_Message
    data = base64.b64encode(png(4, 4)).decode()
    for msg in (mapping.action_message('click', TOOLS['click'], 'described'),
                mapping.observation_message({'content': [{'type': 'image', 'data': data, 'mimeType': 'image/png'}]}),
                mapping.control_request('initialize', {'protocolVersion': '2025-03-26'})):
        parsed = NLIP_Message(**msg)
        assert parsed.format == msg['format'] and len(parsed.submessages or []) == len(msg.get('submessages', []))
