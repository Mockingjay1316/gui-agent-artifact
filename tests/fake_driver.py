"""A stand-in for Cua Driver's MCP streamable-HTTP end-point, for tests."""
import base64
import json

from fastapi import FastAPI, Request, Response

from tests.test_messages import png

SCREENSHOT = base64.b64encode(png()).decode()
TOOLS = [{'name': 'get_desktop_state', 'description': 'Screenshot', 'inputSchema': {'type': 'object', 'properties': {}}},
         {'name': 'type_text', 'description': 'Type', 'inputSchema': {'type': 'object', 'properties': {'text': {'type': 'string'}}}}]


def create_driver(token='driver-token', sse=False):
    app = FastAPI()
    app.state.calls = []

    @app.post('/mcp')
    async def mcp(request: Request):
        if request.headers.get('authorization') != f'Bearer {token}':
            return Response(status_code=401)
        body = await request.json()
        app.state.calls.append({'body': body, 'session': request.headers.get('mcp-session-id')})
        if 'id' not in body:
            return Response(status_code=202)
        method, params = body['method'], body.get('params', {})
        headers = {}
        if method == 'initialize':
            result = {'protocolVersion': params.get('protocolVersion', '2025-03-26'), 'capabilities': {'tools': {}},
                      'serverInfo': {'name': 'cua-driver', 'version': '0.53.0'}, 'instructions': 'Driver instructions'}
            headers['mcp-session-id'] = 'session-1'
        elif method == 'tools/list':
            result = {'tools': TOOLS}
        elif method == 'ping':
            result = {}
        elif method == 'tools/call' and params['name'] == 'get_desktop_state':
            result = {'content': [{'type': 'text', 'text': 'Desktop with 1 window.'},
                                  {'type': 'image', 'data': SCREENSHOT, 'mimeType': 'image/png'}], 'isError': False}
        elif method == 'tools/call' and params['name'] == 'type_text':
            result = {'content': [{'type': 'text', 'text': f'Typed {len(params["arguments"]["text"])} characters.'}]}
        else:
            reply = {'jsonrpc': '2.0', 'id': body['id'], 'error': {'code': -32602, 'message': 'Unknown tool'}}
            return Response(json.dumps(reply), media_type='application/json')
        reply = {'jsonrpc': '2.0', 'id': body['id'], 'result': result}
        if sse:
            return Response(f'event: message\ndata: {json.dumps(reply)}\n\n', media_type='text/event-stream', headers=headers)
        return Response(json.dumps(reply), media_type='application/json', headers=headers)

    return app
