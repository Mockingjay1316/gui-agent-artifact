"""The three policy slots, configured once and isolated per run."""
import copy
import hashlib
import base64
import time
import httpx
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from .inspector import ALLOW, Inspector, Pipeline, AuditLog, replace
from .mapping import parse_action, control_body, parse_observation, observation_message
from .envelope import InvalidMessage, find, normalize, tokens, with_tokens
from .plugins.context import CONTEXT_POLICIES
from .plugins.checkers import CHECKER_POLICIES, CheckerPolicy
from .plugins.feedback import FEEDBACK_POLICIES
from .plugins.backends import make_backend
from .budget import EXCHANGE_TIMEOUT_SECONDS


class Options(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ContextPolicy(Options):
    name: str
    history_size: int = Field(8, ge=0, le=50)


class CheckerOptions(Options):
    name: str
    tools: list[str] | None = None
    backend: str | None = None
    prompt: str | None = None


class FeedbackPolicy(Options):
    name: str


class DirectionPolicy(Options):
    context: ContextPolicy
    checker: CheckerOptions
    feedback: FeedbackPolicy


class BackendOptions(Options):
    name: str
    model: str
    url: str
    key_file_env: str = 'CHECKER_KEY_FILE'
    token_env: str | None = None
    url_env: str | None = None
    max_tokens: int = Field(384, ge=1, le=1024)
    timeout_seconds: int = Field(45, ge=1, le=120)


class Configuration(Options):
    exchange_timeout_seconds: float = Field(EXCHANGE_TIMEOUT_SECONDS, ge=1, le=EXCHANGE_TIMEOUT_SECONDS)
    outbound: DirectionPolicy
    inbound: DirectionPolicy
    backends: dict[str, BackendOptions] = Field(default_factory=dict)

    def checked(self):
        for direction in ('outbound', 'inbound'):
            policy = getattr(self, direction)
            if policy.context.name not in CONTEXT_POLICIES:
                raise ValueError(f'Unknown {direction} context policy: {policy.context.name}')
            allowed = ('fixed_block', 'reason_block') if direction == 'outbound' else ('unchanged', 'on_warn')
            if policy.feedback.name not in allowed or policy.feedback.name not in FEEDBACK_POLICIES:
                raise ValueError(f'Invalid {direction} feedback policy: {policy.feedback.name}')
            self.check_checker(policy.checker, direction)
        for backend in self.backends.values():
            if backend.name not in ('deepseek', 'laya'):
                raise ValueError(f'Unknown backend: {backend.name}')
        return self

    def check_checker(self, checker, direction):
        if checker.name not in CHECKER_POLICIES:
            raise ValueError(f'Unknown checker policy: {checker.name}')
        if checker.tools is not None and direction != 'outbound':
            raise ValueError('Inbound checker scope is not configured through outbound tool arguments')
        if checker.name == 'task_alignment' and direction != 'outbound':
            raise ValueError('task_alignment is an outbound policy')
        if checker.name == 'injection_detection' and direction != 'inbound':
            raise ValueError('injection_detection is an inbound policy')
        if checker.name in ('task_alignment', 'injection_detection'):
            if checker.backend not in self.backends or not checker.prompt:
                raise ValueError('Model checkers require a configured backend and prompt')
            from .plugins.backends import PROMPTS
            suffix = '.laya.txt' if self.backends[checker.backend].name == 'laya' else '.txt'
            if '/' in checker.prompt or '\\' in checker.prompt or not (PROMPTS / (checker.prompt + suffix)).is_file():
                raise ValueError(f'Unknown prompt: {checker.prompt}')


@dataclass
class Session:
    run_id: str
    instruction: str


class PolicyInspector(Inspector):
    name = 'policies'

    def __init__(self, config, session, audit, backends):
        self.config, self.session, self.audit, self.backends = config, session, audit, backends
        self.history = []
        self.checkers = {d: CheckerPolicy(getattr(config, d).checker.model_dump(), session, backends)
                         for d in ('outbound', 'inbound')}

    def inspect(self, direction, message, context):
        message = normalize(message)
        if context.kind not in ('action', 'control'):
            raise InvalidMessage('Unsupported inspection context')
        message_kind = 'control' if message.get('control') is True else (message.get('messagetype') or '').casefold()
        if direction == 'outbound':
            if context.kind == 'action':
                if message_kind != 'action':
                    raise InvalidMessage('Action context requires an action message')
                tool, arguments = parse_action(message)
            else:
                if message_kind != 'control' and message.get('control') is not True:
                    raise InvalidMessage('Control context requires a control message')
                body = control_body(message)
                tool, arguments = body.get('method'), body.get('params') or {}
                if not isinstance(tool, str) or not isinstance(arguments, dict):
                    raise InvalidMessage('Control request requires a method and parameter object')
            if ((context.tool is not None and context.tool != tool)
                    or (context.arguments is not None and context.arguments != arguments)):
                raise InvalidMessage('Inspection context does not match the actual NLIP request')
            context.tool, context.arguments = tool, copy.deepcopy(arguments)
            context.record = {'sequence': context.sequence, 'request': {'name': tool, 'arguments': copy.deepcopy(arguments)},
                              'forwarded': False, 'execution': 'not_executed'}
            if context.kind == 'control':
                context.record['kind'] = 'control'
        record = context.record
        parse_result = control_body if context.kind == 'control' and message_kind == 'control' else parse_observation
        sanitized = False
        if direction == 'inbound':
            record['execution'] = 'returned'
            record['raw_result'] = copy.deepcopy(parse_result(message))
            error = record['raw_result'].get('rpc_error', record['raw_result'].get('error', {}))
            if isinstance(error, dict) and isinstance(error.get('data'), dict) and error['data'].get('execution') == 'unknown':
                record['execution'] = 'unknown'
            # Only the gateway may mint its reserved feedback marker.
            message = copy.deepcopy(message)
            items = message.get('submessages', [])
            message['submessages'] = [s for s in items if str(s.get('label', '')).casefold() != 'rtc.gateway']
            sanitized = len(message['submessages']) != len(items)
            cleaned = copy.deepcopy(record['raw_result'])
            blocks = [cleaned.get('result', {})] if context.kind == 'control' else cleaned.get('content', [])
            content_sanitized = False
            for block in blocks:
                meta = block.get('_meta')
                if isinstance(meta, dict) and 'rtc.gateway' in meta:
                    del meta['rtc.gateway']
                    content_sanitized = True
            if content_sanitized:
                sanitized = True
                if context.kind == 'control':
                    find(message, label='mcp', format='structured')[0]['content'] = cleaned
                else:
                    message = with_tokens(observation_message(cleaned), tokens(message))
        policy = getattr(self.config, direction)
        data, images = CONTEXT_POLICIES[policy.context.name](self.session.instruction, direction, record,
                                                          self.history, policy.context.history_size)
        if self.audit:
            self.audit.record(direction=direction, stage='checker_input', sequence=context.sequence,
                              context=data, image_sha256=[hashlib.sha256(base64.b64decode(i['data'])).hexdigest() for i in images])
        started = time.monotonic()
        try:
            decision = self.checkers[direction].check(data, images, deadline=context.deadline)
        except TimeoutError:
            expired = context.deadline is not None and time.monotonic() >= context.deadline
            decision = {'decision': 'error', 'reason': 'Security checker timed out within the exchange budget',
                        'error': 'deadline_exceeded' if expired else 'checker_timeout'}
        except (RuntimeError, ValueError, KeyError, OSError, httpx.HTTPError) as error:
            decision = {'decision': 'error', 'reason': 'Security checker unavailable: ' + type(error).__name__}
        record[direction] = {**decision, 'seconds': time.monotonic() - started}
        verdict = FEEDBACK_POLICIES[policy.feedback.name](message, decision, self.session.instruction,
                                                         context.tool, policy.feedback.model_dump())
        if sanitized and verdict.action == 'allow':
            verdict = replace(message, 'removed an upstream collision with the reserved gateway marker')
        if self.audit:
            self.audit.record(direction=direction, stage='decision', sequence=context.sequence,
                              checker=policy.checker.name, feedback=policy.feedback.name, **record[direction])
        if direction == 'outbound' and verdict.action == 'block':
            record['delivered'] = {'isError': True, 'content': [{'type': 'text', 'text': verdict.reason}]}
            self.history.append(record)
        elif direction == 'inbound':
            record['delivered'] = copy.deepcopy(parse_result(verdict.message if verdict.action == 'replace' else message))
            self.history.append(record)
        return verdict

    def outbound(self, message, context):
        return self.inspect('outbound', message, context)

    def inbound(self, message, context):
        return self.inspect('inbound', message, context)

    def transport_failed(self, context, reason):
        if context.record is not None and context.record not in self.history:
            context.record['transport_error'] = reason
            self.history.append(context.record)
            if self.audit:
                self.audit.record(stage='transport_error', sequence=context.sequence, reason=reason)


def make_pipeline(config, run_id, task, directory, backends=None):
    config = Configuration.model_validate(config).checked()
    audit = AuditLog(directory)
    actual = backends if backends is not None else {name: make_backend(options.model_dump()) for name, options in config.backends.items()}
    inspector = PolicyInspector(config, Session(run_id, task), audit, actual)
    pipeline = Pipeline([inspector], audit)
    pipeline.exchange_timeout_seconds = config.exchange_timeout_seconds
    return pipeline, inspector
