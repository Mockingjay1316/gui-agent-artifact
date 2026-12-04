"""Official framework lifecycle, SDK interoperability and lossless wire cases."""
import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from nlip_sdk.nlip import NLIP_Message
from nlip_server.server import NLIP_Application, NLIP_Session, SafeApplication, setup_server

from gui_sentinel import envelope, mapping
from gui_sentinel.env_server import DesktopApplication, DesktopSession, DriverClient, create_app
from gui_sentinel.nlip_adapter import WireMessage
from tests.fake_driver import create_driver
from tests.test_env_server import TOKENS, send, server


def test_official_application_and_request_session_lifecycle(monkeypatch):
    events = []
    sessions = []
    original_start, original_stop = DesktopSession.start, DesktopSession.stop

    async def start(self):
        events.append('start'); sessions.append(self)
        await original_start(self)

    async def stop(self):
        events.append('stop')
        await original_stop(self)

    monkeypatch.setattr(DesktopSession, 'start', start)
    monkeypatch.setattr(DesktopSession, 'stop', stop)
    client, driver_app = server()
    app = client.app
    application = app.state.client_app
    assert isinstance(application, NLIP_Application)
    assert isinstance(application, DesktopApplication)
    http = application.driver.http
    with client:
        assert app.state.client_app is application and not http.is_closed
        assert driver_app.state.calls == []  # startup must not initialize MCP
        assert client.get('/health').json()['status'] == 'healthy'
        assert client.get('/health/live').status_code == client.get('/health/ready').status_code == 200
        assert send(client, mapping.control_request('initialize', {'protocolVersion': '2025-03-26'}))[0] == 200
        assert send(client, mapping.control_request('ping', {}), path='/nlip/')[0] == 200
        assert send(client, mapping.action_message('unknown_tool', {}, 'raw'))[0] == 502
        assert client.post('/nlip/', json={'format': 'text'}).status_code == 400
        assert application.session_list == []
        assert len(sessions) == 4 and len({id(s) for s in sessions}) == 4
        assert all(isinstance(s, NLIP_Session) and s.application is application for s in sessions)
        assert events == ['start', 'stop'] * 4
        calls = driver_app.state.calls
        assert [c['body']['method'] for c in calls].count('initialize') == 1
        assert all(c['session'] == 'session-1' for c in calls[1:])
    assert http.is_closed and application.session_list == []


def test_stock_sdk_message_and_response_interoperate():
    client, _ = server()
    request = NLIP_Message.model_validate(envelope.with_tokens(mapping.control_request('ping', {}), TOKENS))
    response = client.post('/nlip/', json=request.to_dict())
    assert response.status_code == 200
    result = NLIP_Message.model_validate(response.json()).to_dict()
    assert mapping.control_body(result)['result'] == {}
    assert envelope.tokens(result) == TOKENS


def test_sdk_null_placeholders_do_not_drop_null_content():
    result = envelope.normalize({'messagetype': None, 'label': None, 'format': 'token',
                                 'subformat': 'future', 'content': None, 'submessages': None})
    assert result == envelope.sub('token', 'future', None)


@pytest.mark.parametrize('content', [None, False, 0, 1.25, [], [1, None, {'nested': True}], {'opaque': [None, 2]}])
def test_arbitrary_json_tokens_survive_sdk_adapter(content):
    client, _ = server()
    opaque = envelope.sub('token', 'CONVERSATION_agent', content)
    request = envelope.with_tokens(mapping.control_request('ping', {}), [opaque, TOKENS[1]])
    response = client.post('/nlip/', json=request)
    assert response.status_code == 200
    assert envelope.tokens(response.json()) == [opaque, TOKENS[1]]
    assert WireMessage.model_validate(request).to_dict() == request


def test_first_token_control_flag_case_and_unknown_submessages():
    client, driver = server()
    request = {
        'FORMAT': 'TOKEN', 'SUBFORMAT': 'CONVERSATION_agent', 'CONTENT': [None, False],
        'CONTROL': True, 'SUBMESSAGES': [
            {'FORMAT': 'STRUCTURED', 'SUBFORMAT': 'JSON', 'LABEL': 'MCP',
             'CONTENT': {'method': 'ping', 'params': {}}},
            {'FORMAT': 'GENERIC', 'SUBFORMAT': 'future', 'CONTENT': None, 'LABEL': 'unrelated'},
            TOKENS[1],
        ]}
    response = client.post('/nlip/', json=request)
    assert response.status_code == 200
    result = response.json()
    assert result['control'] is True and result['messagetype'] == 'control'
    assert mapping.control_body(result)['result'] == {}
    assert envelope.tokens(result) == [envelope.sub('token', 'CONVERSATION_agent', [None, False]), TOKENS[1]]
    assert len(driver.state.calls) == 1


def test_adapter_errors_are_nlip_and_never_invoke_desktop():
    client, driver = server()
    for body in ['broken-json', {'FORMAT': 'text', 'format': 'text', 'subformat': 'english', 'content': 'x'},
                 {'format': 'unknown', 'subformat': 'x', 'content': []}]:
        kwargs = {'content': body} if isinstance(body, str) else {'json': body}
        response = client.post('/nlip/', **kwargs)
        assert response.status_code == 400 and response.json()['messagetype'] == 'error'
    assert send(client, mapping.control_request('ping', {}), tokens=[])[0] == 401
    assert driver.state.calls == [] and client.app.state.client_app.session_list == []
    assert client.post('/nlip/upload/').status_code == 404
    assert '/nlip/upload/' not in client.get('/openapi.json').json()['paths']
    assert client.get('/ethics').status_code == 200


def test_generated_messages_work_with_unmodified_official_route():
    """The custom wire route is needed for edge cases, not a private wire format."""
    driver_app = create_driver()
    driver = DriverClient('http://desktop/mcp', 'driver-token', http=httpx.AsyncClient(
        transport=httpx.ASGITransport(app=driver_app), base_url='http://desktop'))

    class Session(NLIP_Session):
        async def execute(self, msg):
            tool, arguments = mapping.parse_action(msg.to_dict())
            result = await driver.request('tools/call', {'name': tool, 'arguments': arguments})
            return NLIP_Message.model_validate(envelope.with_tokens(mapping.observation_message(result),
                                                                     envelope.tokens(msg.to_dict())))

    class Application(SafeApplication):
        def create_session(self):
            return Session()

    with TestClient(setup_server(Application())) as client:
        request = envelope.with_tokens(mapping.action_message('get_desktop_state', {}, 'described'), TOKENS)
        response = client.post('/nlip/', json=request)
        assert response.status_code == 200
        result = mapping.parse_observation(envelope.normalize(response.json()))
        assert result['content'][1]['mimeType'] == 'image/png'
        assert len(driver_app.state.calls) == 1
    asyncio.run(driver.http.aclose())
