"""NLIP messages (ECMA-430): construction, validation, lookup and token handling.

A message is its first submessage (`format`, `subformat`, `content`, optional `messagetype`) plus
an ordered `submessages` list. Field names are case-insensitive; this module writes lowercase
names and normalizes received ones before reading them.
"""
import copy
import json

import jsonschema

FORMATS = ('text', 'token', 'structured', 'binary', 'location', 'generic')

# ECMA-430 Annex A, with field names lowercased to match normalize().
_ITEM = {
    'type': 'object',
    'properties': {
        'label': {'type': 'string'},
        'format': {'type': 'string', 'enum': list(FORMATS)},
        'subformat': {'type': 'string'},
        'content': {'type': ['string', 'number', 'object', 'array', 'boolean', 'null']},
    },
    'required': ['format', 'subformat', 'content'],
}
SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'title': 'NLIP Message Schema',
    'type': 'object',
    'properties': {
        'messagetype': {'type': 'string'},
        'format': {'type': 'string', 'enum': list(FORMATS)},
        'subformat': {'type': 'string'},
        'content': {'type': ['string', 'number', 'object', 'array', 'boolean', 'null']},
        'submessages': {'type': 'array', 'items': _ITEM},
    },
    'required': ['format', 'subformat', 'content'],
}


class InvalidMessage(ValueError):
    pass


def sub(format, subformat, content, label=None):
    item = {'format': format, 'subformat': subformat, 'content': content}
    return {'label': label, **item} if label is not None else item


def message(format, subformat, content, *, messagetype=None, submessages=()):
    msg = {'format': format, 'subformat': subformat, 'content': content}
    if messagetype is not None:
        msg = {'messagetype': messagetype, **msg}
    if submessages:
        msg['submessages'] = list(submessages)
    return msg


def normalize(data):
    """Lowercase the field names of a received message and its submessages, then validate it."""
    if not isinstance(data, dict):
        raise InvalidMessage('An NLIP message is a JSON object')
    def lower(item):
        # ECMA-430 clause 5: capitalization is not relevant to the name or value of a field.
        if any(not isinstance(key, str) for key in item):
            raise InvalidMessage('NLIP field names must be strings')
        lowered = [key.lower() for key in item]
        if len(set(lowered)) != len(lowered):
            raise InvalidMessage('Duplicate case-insensitive NLIP field')
        item = {key.lower(): value for key, value in item.items()}
        # The reference SDK's default HTTP serialization includes unset optional
        # fields as null. Treat those placeholders as absent, never content=null.
        for key in ('label', 'messagetype', 'submessages'):
            if item.get(key) is None:
                item.pop(key, None)
        if isinstance(item.get('format'), str):
            item['format'] = item['format'].lower()
        return item
    msg = lower(data)
    if isinstance(msg.get('submessages'), list):
        msg['submessages'] = [lower(item) if isinstance(item, dict) else item for item in msg['submessages']]
    try:
        jsonschema.validate(msg, SCHEMA)
    except jsonschema.ValidationError as error:
        raise InvalidMessage(error.message) from None
    return msg


def find(msg, *, label=None, format=None, subformat=None):
    """Submessages matching all the given fields, in order. Subformats compare case-insensitively."""
    return [item for item in msg.get('submessages', [])
            if (label is None or str(item.get('label', '')).casefold() == label.casefold())
            and (format is None or item['format'].casefold() == format.casefold())
            and (subformat is None or item['subformat'].lower() == subformat.lower())]


def tokens(msg):
    first = [{k: msg[k] for k in ('format', 'subformat', 'content')}] if msg['format'] == 'token' else []
    return first + [item for item in msg.get('submessages', []) if item['format'] == 'token']


def with_tokens(msg, token_items):
    """A copy of `msg` carrying `token_items` (ECMA-430 6.2: echo tokens the peer created)."""
    result = copy.deepcopy(msg)
    extra = []
    for item in token_items:
        if not has_token(result, item):
            extra.append(copy.deepcopy(item))
    if extra:
        result['submessages'] = result.get('submessages', []) + extra
    return result


def token_content(msg, prefix):
    """Content of the first token whose subformat starts with `prefix` (e.g. 'authentication')."""
    for item in tokens(msg):
        if item['subformat'].lower().split('_', 1)[0] == prefix.lower():
            return item['content']
    return None


def has_token(msg, expected):
    # Opaque token content may be any JSON value, not just a hashable string.
    return any(all(item[k] == expected[k] for k in ('format', 'subformat', 'content')) for item in tokens(msg))


def token_key(item):
    return json.dumps([item['format'], item['subformat'], item['content']], sort_keys=True)
