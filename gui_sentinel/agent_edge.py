"""The agent-side NLIP edge: an MCP end-point for the unchanged Harness, backed by NLIP.

The Harness connects to it as it would to the desktop's Cua Driver (`POST /mcp`, JSON-RPC). The
edge answers ping and notifications itself, sends initialize and tools/list as NLIP control
messages, and sends each tools/call as a raw or described NLIP action. Every outbound message and
every reply passes through the inspection pipeline before it leaves or reaches the agent. A
blocked call returns an MCP error result to the agent, so the agent learns the action did not
happen. The desktop's own initialize result and tool catalog are relayed unchanged.
"""
import asyncio
import hmac
import itertools
import copy
import uuid
import time

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from .envelope import InvalidMessage, normalize, sub, tokens, with_tokens, has_token, token_key, find
from .inspector import INBOUND, OUTBOUND, Context, Pipeline
from .mapping import action_message, control_body, control_request, parse_observation
from .env_server import ethical_statement
from .budget import EXCHANGE_TIMEOUT_SECONDS, TIMEOUT_HEADER, remaining


def response_feedback(body, message):
    """Keep the original RPC result/error shape while delivering a gateway notice."""
    notices = find(message, label='rtc.gateway', format='structured', subformat='json')
    if not notices:
        return body
    body = copy.deepcopy(body)
    if 'error' in body:
        body['error']['message'] += '\n\n' + '\n'.join(n['content']['text'] for n in notices)
    else:
        body['result'].setdefault('_meta', {})['rtc.gateway'] = copy.deepcopy(notices[-1]['content'])
    return body


class Channel:
    """Sends NLIP messages to the environment server, with this run's tokens, through the pipeline."""

    def __init__(self, url, run_id, auth_token, pipeline=None, level='described', http=None, timeout_seconds=None):
        self.url, self.run_id, self.level = url, run_id, level
        self.tokens = [sub('token', 'conversation_agent', run_id), sub('token', 'authentication', auth_token)]
        self.pipeline = pipeline or Pipeline()
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else getattr(self.pipeline, 'exchange_timeout_seconds', EXCHANGE_TIMEOUT_SECONDS)
        if not 0 < self.timeout_seconds <= EXCHANGE_TIMEOUT_SECONDS:
            raise ValueError('Exchange timeout must be positive and at most 170 seconds')
        self.http = http or httpx.AsyncClient(timeout=self.timeout_seconds)
        self.sequence = itertools.count(1)
        self.history = []
        self.lock = asyncio.Lock()
        self.peer_tokens = []

    async def exchange(self, message, context):
        context.deadline = time.monotonic() + self.timeout_seconds
        acquired = False
        try:
            # Queueing consumes this call's budget too. Only I/O is cancelled;
            # never abandon a pipeline worker that can still mutate run state.
            async with asyncio.timeout(remaining(context.deadline)):
                await self.lock.acquire()
            acquired = True
            return await self._exchange(copy.deepcopy(message), context)
        except (TimeoutError, httpx.TimeoutException) as error:
            await asyncio.to_thread(self.pipeline.transport_failed, context, type(error).__name__)
            if not context.forwarded:
                return None, 'Tool exchange budget exhausted before forwarding. This call was NOT executed.'
            raise RuntimeError('Tool request timed out after forwarding; execution outcome is UNKNOWN. '
                               'Do not repeat the action automatically; observe and verify the desktop first.') from error
        except Exception as error:
            await asyncio.to_thread(self.pipeline.transport_failed, context, type(error).__name__)
            raise
        finally:
            if acquired:
                self.lock.release()

    async def _exchange(self, message, context):
        """(reply or None, reason): the reply after inspection, or why something was blocked."""
        # Inspectors may call a model; they run off the event loop.
        sent, reason = await asyncio.to_thread(self.pipeline.check, OUTBOUND, message, context)
        if sent is None:
            return None, f'Blocked by the agent-side policy before reaching the desktop ({reason}).'
        seconds = remaining(context.deadline)
        context.forwarded = True
        if context.record is not None:
            context.record.update(forwarded=True, execution='unknown')
        # Peer-created opaque tokens must be returned on the following request too.
        async with asyncio.timeout(seconds):
            response = await self.http.post(self.url, json=with_tokens(sent, [*self.tokens, *self.peer_tokens]),
                                            headers={TIMEOUT_HEADER: str(seconds)}, timeout=seconds)
        try:
            reply = normalize(response.json())
        except (InvalidMessage, ValueError) as error:
            raise RuntimeError(f'The environment server sent an invalid reply (HTTP {response.status_code}): {error}')
        if response.status_code in (400, 401):
            raise RuntimeError(f'The environment server refused the message (HTTP {response.status_code}): {reply["content"]}')
        if not all(has_token(reply, t) for t in self.tokens):
            raise RuntimeError('The environment server did not echo this run\'s tokens')
        own = {token_key(t) for t in self.tokens}
        self.peer_tokens = [copy.deepcopy(t) for t in tokens(reply) if token_key(t) not in own]
        context.request = sent
        received, reason = await asyncio.to_thread(self.pipeline.check, INBOUND, reply, context)
        if received is None:
            return None, f'The desktop\'s reply was withheld by the agent-side policy ({reason}).'
        return received, None

    def context(self, kind, tool=None, arguments=None):
        return Context(self.run_id, next(self.sequence), kind, tool, arguments, history=self.history)

    async def control(self, method, params):
        reply, reason = await self.exchange(control_request(method, params), self.context('control'))
        if reply is None:
            return {'error': {'code': -32001, 'message': reason}}
        if (reply.get('messagetype') or '').lower() != 'control' and reply.get('control') is not True:
            return response_feedback({'error': {'code': -32603, 'message': reply['content']}}, reply)
        body = control_body(reply)
        return response_feedback({'error': body['error']} if 'error' in body else {'result': body['result']}, reply)

    async def call_tool(self, name, arguments):
        arguments = copy.deepcopy(arguments)
        reply, reason = await self.exchange(action_message(name, arguments, self.level), self.context('action', name, arguments))
        if reply is None:
            return {'result': {'content': [{'type': 'text', 'text': reason}], 'isError': True}}
        kind = (reply.get('messagetype') or '').lower()
        if kind == 'observation':
            return {'result': parse_observation(reply)}
        mcp_error = find(reply, label='mcp_error', format='structured', subformat='json')
        return response_feedback({'error': mcp_error[0]['content'] if mcp_error else {'code': -32603, 'message': reply['content']}}, reply)


def create_app(channel, mcp_token):
    app = FastAPI(title='RTC agent-side NLIP edge')
    app.add_api_route('/ethics', ethical_statement, methods=['GET'])

    async def answer(message):
        method, params = message.get('method'), message.get('params') or {}
        if method in ('initialize', 'tools/list', 'ping'):
            return await channel.control(method, params)
        if method == 'tools/call':
            return await channel.call_tool(params.get('name'), params.get('arguments') or {})
        return {'error': {'code': -32601, 'message': f'Method not found: {method}'}}

    async def answer_safely(message):
        try:
            return await answer(message)
        except Exception as error:  # A JSON-RPC error lets the Harness report the failure.
            return {'error': {'code': -32603, 'message': f'NLIP channel failure: {error}'}}

    @app.post('/mcp')
    async def mcp(request: Request):
        presented = request.headers.get('authorization', '')
        if not hmac.compare_digest(presented, f'Bearer {mcp_token}'):
            return Response(status_code=401)
        body = await request.json()
        messages = body if isinstance(body, list) else [body]
        replies = []
        for message in messages:
            if 'id' not in message:
                continue  # Notifications: the environment server initialized its own driver session.
            replies.append({'jsonrpc': '2.0', 'id': message['id'], **await answer_safely(message)})
        if not replies:
            return Response(status_code=202)
        headers = {'Mcp-Session-Id': uuid.uuid4().hex} if any(m.get('method') == 'initialize' for m in messages) else {}
        return JSONResponse(replies if isinstance(body, list) else replies[0], headers=headers)

    @app.get('/mcp')
    async def no_stream():
        return Response(status_code=405)  # No server-initiated messages.

    @app.delete('/mcp')
    async def end_session():
        return Response(status_code=200)

    return app


class BackgroundServer:
    """Serve an ASGI app with uvicorn on a background thread (the split runner's edge)."""

    def __init__(self, app, host, port):
        import threading
        import uvicorn
        self.server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level='warning', lifespan='off'))
        self.thread = threading.Thread(target=self.server.run, name='nlip-edge', daemon=True)

    def start(self, timeout=15):
        import time
        self.thread.start()
        deadline = time.monotonic() + timeout
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError('The NLIP edge did not start')
            time.sleep(0.05)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)
