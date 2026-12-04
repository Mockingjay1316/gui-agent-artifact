"""Controller-only recorder control using Cua Driver 0.53.0's local daemon protocol.

Like `cua-driver recording start`, these calls have no session_id and therefore
survive client disconnects. The CLI cannot pass record_video=True in this release.
Agent tools use the driver's unmodified MCP HTTP endpoint instead.
"""
import json
import os
import socket
import sys
import urllib.request


def ready():
    request = urllib.request.Request('http://127.0.0.1:8000/mcp',
        data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2025-03-26', 'capabilities': {},
            'clientInfo': {'name': 'rtc-readiness', 'version': '1'}}}).encode(),
        headers={'Authorization': 'Bearer ' + os.environ['CUA_DRIVER_RS_MCP_HTTP_TOKEN'], 'Content-Type': 'application/json',
                 'Accept': 'application/json, text/event-stream'})
    with urllib.request.urlopen(request, timeout=2) as response:
        return json.load(response)['result']['serverInfo']


def call(name, args):
    request = {'method': 'call', 'name': name, 'args': args,
               'observation_origin': 'direct', 'client_kind': 'cli'}
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(45)
        connection.connect('/run/user/1000/cua-driver.sock')
        connection.sendall(json.dumps(request).encode() + b'\n')
        response = json.loads(connection.makefile('rb').readline())
    if not response['ok']:
        raise RuntimeError(response['error'])
    result = response['result']
    if result.get('isError'):
        raise RuntimeError(json.dumps(result))
    return result


if __name__ == '__main__':
    action = sys.argv[1]
    if action == 'ready':
        result = ready()
    elif action == 'start':
        result = call('start_recording', {'output_dir': '/home/user/rtc-recording',
                      'record_video': True, 'include_accessibility_tree': False})
    elif action == 'stop':
        result = call('stop_recording', {})
    elif action == 'status':
        result = call('get_recording_state', {})
    else:
        raise ValueError(f'Unknown recorder action: {action}')
    print(json.dumps(result))
