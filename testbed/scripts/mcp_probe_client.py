"""Stdlib HTTP client for component probes; the real agent uses Harness's MCP client."""
import http.client
import json
import os


class ProbeClient:
    def __init__(self):
        self.connection = http.client.HTTPConnection('127.0.0.1', 8000, timeout=45)
        self.headers = {'Authorization': 'Bearer ' + os.environ['CUA_DRIVER_RS_MCP_HTTP_TOKEN'], 'Content-Type': 'application/json',
                        'Accept': 'application/json, text/event-stream'}
        self.request('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                     'clientInfo': {'name': 'rtc-probe', 'version': '1'}})

    def request(self, method, params):
        self.connection.request('POST', '/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1,
                                'method': method, 'params': params}), self.headers)
        response = self.connection.getresponse()
        body = json.loads(response.read())
        if response.getheader('Mcp-Session-Id'):
            self.headers['Mcp-Session-Id'] = response.getheader('Mcp-Session-Id')
        assert response.status == 200 and 'error' not in body, body
        return body['result']

    def call(self, name, arguments):
        result = self.request('tools/call', {'name': name, 'arguments': arguments})
        assert not result.get('isError'), result
        return result
