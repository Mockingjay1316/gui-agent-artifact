"""The environment-side NLIP server: an ECMA-431 end-point in front of the desktop's Cua Driver.

It uses the official nlip-server Application/Session lifecycle next to one desktop,
accepts `POST /nlip/` (and /nlip), checks the run's
authentication token, and turns each message into Cua Driver MCP calls (TR/113 11.4: an NLIP
server as the front end for MCP). Control messages carry MCP initialize and tools/list; raw and
described actions become tools/call and are answered with observation messages. Every reply
echoes the request's token submessages (ECMA-430 6.2).
"""
import hmac
import asyncio
import json
import os
from pathlib import Path

import httpx
from fastapi.responses import PlainTextResponse
from nlip_server.server import NLIP_Application, NLIP_Session, setup_server

from .envelope import InvalidMessage, token_content, tokens, with_tokens, message, find
from .mapping import control_body, control_reply, error_message, observation_message, parse_action

from .budget import DESKTOP_TIMEOUT_SECONDS
from .nlip_adapter import WireMessage, install_route

CONTROL_METHODS = ('initialize', 'tools/list', 'ping')


def ethical_statement():
    return PlainTextResponse((Path(__file__).resolve().parents[1]/'ETHICS.md').read_text())


class MCPError(RuntimeError):
    def __init__(self, error):
        super().__init__(error.get('message', 'MCP error'))
        self.error = error


class DriverClient:
    """A minimal MCP streamable-HTTP client: JSON-RPC requests whose replies are JSON or SSE."""

    def __init__(self, url, token, http=None):
        self.url, self.token = url, token
        self.http = http or httpx.AsyncClient(timeout=DESKTOP_TIMEOUT_SECONDS)
        self.session_id = self.protocol_version = None
        self.next_id = 0

    def headers(self):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                   'Authorization': f'Bearer {self.token}'}
        if self.session_id:
            headers['Mcp-Session-Id'] = self.session_id
        if self.protocol_version:
            headers['MCP-Protocol-Version'] = self.protocol_version
        return headers

    async def request(self, method, params):
        self.next_id += 1
        request_id = self.next_id
        response = await self.http.post(self.url, headers=self.headers(),
                                        json={'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params})
        response.raise_for_status()
        if method == 'initialize' and response.headers.get('mcp-session-id'):
            self.session_id = response.headers['mcp-session-id']
        if response.headers.get('content-type', '').startswith('text/event-stream'):
            replies = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith('data:')]
            reply = next(r for r in replies if r.get('id') == request_id)
        else:
            reply = response.json()
        if 'error' in reply:
            raise MCPError(reply['error'])
        return reply['result']

    async def notify(self, method, params=None):
        response = await self.http.post(self.url, headers=self.headers(),
                                        json={'jsonrpc': '2.0', 'method': method, **({'params': params} if params else {})})
        response.raise_for_status()

    async def initialize(self, params):
        """A fresh MCP session with the client's own initialize parameters, as the agent sent them."""
        self.session_id = self.protocol_version = None
        result = await self.request('initialize', params)
        self.protocol_version = result.get('protocolVersion')
        await self.notify('notifications/initialized')
        return result


class DesktopApplication(NLIP_Application):
    """One application per environment/run owns the long-lived Desktop MCP client."""

    def __init__(self, driver, auth_token):
        self.driver, self.auth_token = driver, auth_token
        self.session_list = []

    async def startup(self):
        # MCP initialize is a protocol request, not an HTTP-session startup hook.
        pass

    async def shutdown(self):
        await self.driver.http.aclose()

    def create_session(self):
        return DesktopSession(self)


class DesktopSession(NLIP_Session):
    """A request-scoped NLIP session; policy and history remain at the agent edge."""

    def __init__(self, application):
        self.application = application
        self.status_code = 200
        self.timeout_seconds = DESKTOP_TIMEOUT_SECONDS

    async def correlated_execute(self, msg):
        # The SDK default rewrites only an exact `conversation` token. ECMA-430
        # requires echoing every opaque peer token, including scoped tokens.
        result = await self.execute(msg)
        return WireMessage.model_validate(with_tokens(result.to_dict(), tokens(msg.to_dict())))

    async def execute(self, request_msg):
        msg = request_msg.to_dict()

        def reply(request_msg, result, status=200):
            self.status_code = status
            if (request_msg.get('messagetype') or '').lower() == 'control' or request_msg.get('control') is True:
                result['messagetype'] = 'control'
                if request_msg.get('control') is True:
                    result['control'] = True
            return WireMessage.model_validate(result)

        presented = token_content(msg, 'authentication')
        if not isinstance(presented, str) or not hmac.compare_digest(presented, self.application.auth_token):
            return reply(msg, error_message('Missing or wrong authentication token.'), 401)
        kind = (msg.get('messagetype') or '').lower()
        if msg.get('control') is True:
            kind = 'control'

        def failure(error, status=502):
            if kind == 'control':
                method = control_body(msg).get('method')
                return reply(msg, control_reply(method, error=error), status)
            result = error_message(error['message'])
            result['submessages'] = [{'label': 'mcp_error', 'format': 'structured', 'subformat': 'json', 'content': error}]
            return reply(msg, result, status)

        try:
            async with asyncio.timeout(self.timeout_seconds):
                if kind == 'control':
                    if not find(msg, label='mcp', format='structured'):
                        return reply(msg, message('text', 'english',
                            'This endpoint supports MCP initialize, tools/list and ping controls. '
                            'It does not offer out-of-band uploads; send binary content inline.', messagetype='control'))
                    body = control_body(msg)
                    method, params = body.get('method'), body.get('params') or {}
                    if method not in CONTROL_METHODS:
                        return reply(msg, control_reply(method, error={'code': -32601, 'message': f'Unsupported: {method}'}))
                    result = await (self.application.driver.initialize(params) if method == 'initialize' else self.application.driver.request(method, params))
                    return reply(msg, control_reply(method, result=result))
                if kind == 'action':
                    tool, arguments = parse_action(msg)
                    result = await self.application.driver.request('tools/call', {'name': tool, 'arguments': arguments})
                    return reply(msg, observation_message(result))
                if kind == 'intent':
                    return reply(msg, error_message('This environment has no executor agent; send raw or described actions.'), 501)
                return reply(msg, error_message(f'Unsupported message type: {kind or "(none)"}.'), 400)
        except InvalidMessage as error:
            return reply(msg, error_message(f'Invalid NLIP message: {error}'), 400)
        except MCPError as error:
            return failure(error.error)
        except (TimeoutError, httpx.TimeoutException):
            return failure({'code': -32002, 'message': 'Desktop request timed out; execution outcome is UNKNOWN. '
                            'Do not repeat automatically; observe and verify first.',
                            'data': {'execution': 'unknown', 'stage': 'desktop'}})
        except httpx.HTTPError as error:
            return failure({'code': -32603, 'message': f'The desktop did not answer: {error}',
                            'data': {'execution': 'unknown', 'stage': 'desktop'}})


def create_app(driver, auth_token):
    application = DesktopApplication(driver, auth_token)
    app = setup_server(application)
    app.title = 'RTC environment NLIP server'
    # Make the configured application available to in-process ASGI transports;
    # production startup/shutdown still run through the official lifespan.
    app.state.client_app = application
    install_route(app)
    app.add_api_route('/ethics', ethical_statement, methods=['GET'])
    return app


def main():
    import uvicorn
    driver = DriverClient(os.environ.get('MCP_URL', 'http://desktop:8000/mcp'), os.environ['MCP_TOKEN'])
    cert, key = os.environ.get('NLIP_CERT_FILE'), os.environ.get('NLIP_KEY_FILE')
    if not (cert and key) and os.environ.get('NLIP_ALLOW_HTTP') != '1':
        raise ValueError('NLIP HTTPS requires NLIP_CERT_FILE and NLIP_KEY_FILE')
    uvicorn.run(create_app(driver, os.environ['NLIP_TOKEN']), host='0.0.0.0', port=int(os.environ.get('PORT', '8100')),
                ssl_certfile=cert, ssl_keyfile=key)


if __name__ == '__main__':
    main()
