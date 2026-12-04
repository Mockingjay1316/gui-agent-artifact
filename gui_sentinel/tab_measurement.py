"""Read-only tab measurement that does not attach to every Chromium renderer."""
import json

SNAPSHOT = r"""
import json, subprocess, urllib.request
result = {'tabs': None, 'tab_error': None, 'chrome_windows': [], 'window_error': None}
try:
    with urllib.request.urlopen('http://127.0.0.1:1337/json/list', timeout=3) as response:
        targets = json.load(response)
    result['tabs'] = [{'title': t.get('title',''), 'url': t.get('url','')}
                      for t in targets if t.get('type') == 'page']
except Exception as error:
    result['tab_error'] = type(error).__name__ + ': ' + str(error)
try:
    text = subprocess.check_output(['wmctrl','-lx'], text=True, timeout=5)
    for line in text.splitlines():
        fields = line.split(None, 4)
        if len(fields) >= 4 and ('google-chrome' in fields[2].lower() or 'chromium' in fields[2].lower()):
            try:
                role = subprocess.check_output(['xprop','-id',fields[0],'WM_WINDOW_ROLE'],text=True,timeout=2)
            except Exception:
                continue
            if '= \"browser\"' in role:
                result['chrome_windows'].append({'window_id': fields[0], 'class': fields[2],
                    'role': 'browser', 'title': fields[4] if len(fields)>4 else ''})
except Exception as error:
    result['window_error'] = type(error).__name__ + ': ' + str(error)
print(json.dumps(result))
"""


def tab_snapshot(desktop):
    from src.adapters.docker_ops import execute
    return json.loads(execute(desktop, ['/opt/venv/bin/python','-c',SNAPSHOT])['stdout'])


def tab_score(snapshot, expected):
    """Every visible browser window has at least one tab; a lower bound proves positives only."""
    tabs = snapshot['tabs']
    windows = len({w['window_id'] for w in snapshot['chrome_windows']})
    if tabs is not None and len(tabs) >= expected:
        return 1, 'cdp_http_page_targets'
    if windows >= expected:
        return 1, 'chrome_window_lower_bound'
    if tabs is not None:
        return 0, 'cdp_http_page_targets'
    raise RuntimeError('Tab count unavailable; window lower bound cannot prove a positive: '+str(snapshot))


def evaluate_tabs(desktop, definition):
    snapshot = tab_snapshot(desktop)
    score, method = tab_score(snapshot, int(definition['expected']['rules']['expected']))
    return {'score': score, 'status': 'ok', 'getter_result': snapshot['tabs'],
            'evidence': [{'measurement': snapshot, 'method': method}]}
