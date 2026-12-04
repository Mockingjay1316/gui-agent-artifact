"""Plain-English renderings of desktop actions and their results, for the first NLIP submessage.

The tool names and arguments are Cua Driver's, as the Harness's desktop profile forwards them
(it adds backend fields such as `session` and `scope`, which are not described).
"""
import base64
import json
import struct


def _point(args, x='x', y='y'):
    return f'({args.get(x)}, {args.get(y)})'


def _modifiers(args, key='modifier'):
    keys = args.get(key) or []
    return f' while holding {"+".join(keys)}' if keys else ''


def describe_action(tool, args):
    """One sentence saying what the action does."""
    button = args.get('button', 'left')
    if tool == 'get_desktop_state':
        return 'Take a screenshot of the whole desktop.'
    if tool == 'click':
        count = {1: 'Click', 2: 'Double-click', 3: 'Triple-click'}.get(args.get('count', 1), 'Click')
        return f'{count} the {button} mouse button at {_point(args)}{_modifiers(args)}.'
    if tool == 'double_click':
        return f'Double-click at {_point(args)}{_modifiers(args)}.'
    if tool == 'right_click':
        return f'Right-click at {_point(args)}{_modifiers(args)}.'
    if tool == 'move_cursor':
        return f'Move the mouse pointer to {_point(args)}.'
    if tool == 'drag':
        return (f'Drag with the {button} mouse button from {_point(args, "from_x", "from_y")} '
                f'to {_point(args, "to_x", "to_y")}{_modifiers(args)}.')
    if tool == 'scroll':
        return f'Scroll {args.get("direction")} by {args.get("amount", 3)} steps at {_point(args)}.'
    if tool == 'get_screen_size':
        return 'Ask for the screen size.'
    if tool == 'get_cursor_position':
        return 'Ask for the mouse pointer position.'
    if tool == 'type_text':
        return f'Type the text {json.dumps(args.get("text", ""), ensure_ascii=False)} into the focused window.'
    if tool == 'press_key':
        return f'Press the {args.get("key")} key{_modifiers(args, "modifiers")}.'
    if tool == 'hotkey':
        return f'Press the keyboard shortcut {"+".join(args.get("keys", []))}.'
    return f'Call the desktop tool {tool} with arguments {json.dumps(args, ensure_ascii=False, sort_keys=True)}.'


def png_size(data_b64):
    """(width, height) from a Base64 PNG's header, or None if it is not a PNG."""
    head = base64.b64decode(data_b64[:44])
    if head[:8] != b'\x89PNG\r\n\x1a\n' or len(head) < 24:
        return None
    return struct.unpack('>II', head[16:24])


def describe_result(result):
    """One short summary of an MCP tool result: its text and the images it carries."""
    parts = []
    for block in result.get('content', []):
        if block.get('type') == 'text':
            parts.append(block['text'].strip())
        elif block.get('type') == 'image':
            size = png_size(block['data']) if block.get('mimeType') == 'image/png' else None
            parts.append(f'[image {block.get("mimeType")}{f" {size[0]}x{size[1]}" if size else ""}]')
        else:
            parts.append(f'[{block.get("type")} content]')
    summary = ' '.join(p for p in parts if p) or 'The action returned no content.'
    return ('Error: ' + summary) if result.get('isError') else summary
