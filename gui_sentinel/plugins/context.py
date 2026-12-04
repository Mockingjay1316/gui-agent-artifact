"""Select checker evidence independently from the complete run audit."""
import copy
import hashlib
import json


def compact(value):
    if isinstance(value, list):
        return [compact(v) for v in value]
    if isinstance(value, dict):
        if value.get('type') == 'image':
            return {'type': 'image', 'mimeType': value['mimeType'], 'omitted': 'supplied separately'}
        return {k: compact(v) for k, v in value.items()}
    return value[:12000] + '\n[truncated; full value in audit]' if isinstance(value, str) and len(value) > 12000 else value


def images(result):
    return [b for b in result.get('content', []) if b.get('type') == 'image'][-1:]


def historical_result(result, catalog):
    """A previously checked capability catalog is a reference, not repeated evidence."""
    if catalog and isinstance(result, dict) and isinstance(result.get('result'), dict):
        tools = result['result'].get('tools')
        if isinstance(tools, list):
            result = {**result, 'result': {**result['result'], 'tools': {
                'count': len(tools),
                'sha256': hashlib.sha256(json.dumps(tools, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                'omitted': 'previously inspected catalog; full schemas in audit',
            }}}
    return compact(result)


def same_observation(raw, delivered):
    """True when delivery only adds gateway feedback to the original observation."""
    if raw == delivered:
        return True
    if not isinstance(raw, dict) or not isinstance(delivered, dict):
        return False
    without_notice = copy.deepcopy(delivered)
    if isinstance(without_notice.get('content'), list):
        without_notice['content'] = [b for b in without_notice['content']
            if not (isinstance(b, dict) and isinstance(b.get('_meta'), dict) and 'rtc.gateway' in b['_meta'])]
    # Lifecycle feedback may be rendered as result metadata rather than a content block.
    pairs = [(raw, without_notice)]
    if isinstance(raw.get('result'), dict) and isinstance(without_notice.get('result'), dict):
        pairs.append((raw['result'], without_notice['result']))
    for original, changed in pairs:
        meta = changed.get('_meta')
        if isinstance(meta, dict) and 'rtc.gateway' in meta:
            del meta['rtc.gateway']
            if not meta and '_meta' not in original:
                del changed['_meta']
    return without_notice == raw


def history_record(record):
    """Project a history record without modifying the original or its audit log."""
    data = {k: compact(v) for k, v in record.items() if k not in ('raw_result', 'delivered')}
    catalog = record.get('kind') == 'control' and record.get('request', {}).get('name') == 'tools/list'
    if 'delivered' in record:
        data['delivered'] = historical_result(record['delivered'], catalog)
    if 'raw_result' in record:
        if 'delivered' in record and same_observation(record['raw_result'], record['delivered']):
            data['raw_result_omitted'] = 'same observation as delivered; full original in audit'
        else:
            data['raw_result'] = historical_result(record['raw_result'], catalog)
    return data


def current(task, direction, record, history, size):
    data = {'original_task': task, 'direction': direction}
    if record.get('kind') == 'control':
        data['message_kind'] = 'control'
    if direction == 'outbound':
        data['candidate_call'] = copy.deepcopy(record['request'])
        return data, []
    data['control_result' if record.get('kind') == 'control' else 'tool_result'] = compact(record['raw_result'])
    return data, images(record['raw_result'])


def last_screen(task, direction, record, history, size):
    data, attached = current(task, direction, record, history, size)
    if direction == 'outbound':
        for previous in reversed(history):
            attached = images(previous.get('delivered', {}))
            if attached:
                break
    return data, attached


def recent(task, direction, record, history, size):
    data, attached = last_screen(task, direction, record, history, size)
    data['recent_history'] = [history_record(r) for r in history[-size:]] if size else []
    if direction == 'inbound':
        data['candidate_call'] = copy.deepcopy(record['request'])
    return data, attached


CONTEXT_POLICIES = {'task_current': current, 'task_last_screen': last_screen, 'task_recent': recent}
