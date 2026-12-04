"""Small ECMA-430 wire adapter for nlip-server / nlip-sdk 0.1.3.

Keep the official application and per-request session lifecycle. Its default route
uses the narrower SDK model before execute() and emits non-NLIP HTTP errors, so
replace only that route. Do not patch the installed upstream packages.
"""
import math

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from nlip_sdk.nlip import NLIP_Message, NLIP_SubMessage
from nlip_server.routes.nlip import session_invocation
from pydantic import ConfigDict, JsonValue, StrictBool, model_validator

from .budget import DESKTOP_TIMEOUT_SECONDS, TIMEOUT_HEADER
from .envelope import InvalidMessage, normalize, tokens, with_tokens
from .mapping import error_message


class WireSubMessage(NLIP_SubMessage):
    model_config = ConfigDict(extra='allow')
    content: JsonValue


class WireMessage(NLIP_Message):
    """SDK message with arbitrary JSON content and the control flag retained."""
    model_config = ConfigDict(extra='allow')
    content: JsonValue
    control: StrictBool = False
    submessages: list[WireSubMessage] | None = None

    @model_validator(mode='before')
    @classmethod
    def canonicalize(cls, value):
        return normalize(value)

    def to_dict(self):
        # exclude_none would silently discard opaque token content=null.
        return self.model_dump(mode='json', exclude_unset=True)

    def to_json(self):
        return self.model_dump_json(exclude_unset=True)


def reply(msg, result, status=200):
    if msg and ((msg.get('messagetype') or '').lower() == 'control' or msg.get('control') is True):
        result['messagetype'] = 'control'
        if msg.get('control') is True:
            result['control'] = True
    result = with_tokens(result, tokens(msg)) if msg else result
    return JSONResponse(result, status_code=status)


def install_route(app):
    """Use official session_invocation, with lossless validation and NLIP errors."""
    # Upstream upload is an unauthenticated acknowledgement stub, not a service
    # implemented by this environment. Never advertise or expose it.
    app.router.routes[:] = [route for route in app.router.routes
                           if getattr(route, 'path', None) not in ('/nlip/', '/nlip/upload/')]

    async def handle(request: Request, session=Depends(session_invocation)):
        try:
            msg = WireMessage.model_validate(await request.json())
        except (InvalidMessage, ValueError) as error:
            return reply(None, error_message(f'Invalid NLIP message: {error}'), 400)
        # A deadline is request metadata, never agent/task/history state.
        try:
            seconds = float(request.headers.get(TIMEOUT_HEADER, DESKTOP_TIMEOUT_SECONDS))
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError('Deadline must be finite and positive')
        except ValueError:
            return reply(msg.to_dict(), error_message('Invalid exchange timeout header'), 400)
        session.timeout_seconds = min(seconds, DESKTOP_TIMEOUT_SECONDS)
        result = await session.correlated_execute(msg)
        return JSONResponse(result.to_dict(), status_code=session.status_code)

    app.add_api_route('/nlip/', handle, methods=['POST'])
    app.add_api_route('/nlip', handle, methods=['POST'], include_in_schema=False)
