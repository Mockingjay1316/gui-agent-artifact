"""The agent-side inspection point: every NLIP message passes through it in both directions.

An inspector returns a Verdict for each message: allow it, replace it with another message, or
block it. Inspectors run in order; a replacement is what the next inspector and the receiver
see, and a block stops the message. The audit log records each message as proposed, every
verdict, and what was finally delivered, storing binary content once by hash.
"""
import base64
import copy
import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .mapping import parse_action

OUTBOUND, INBOUND = 'outbound', 'inbound'  # agent to environment, environment to agent


@dataclass
class Verdict:
    action: str  # 'allow', 'replace' or 'block'
    message: dict | None = None
    reason: str | None = None


ALLOW = Verdict('allow')


def replace(message, reason):
    return Verdict('replace', message, reason)


def block(reason):
    return Verdict('block', None, reason)


@dataclass
class Context:
    """What an inspector knows about the exchange: the run, the call and the messages so far."""
    run_id: str
    sequence: int
    kind: str  # 'action' or 'control'
    tool: str | None = None
    arguments: dict | None = None
    request: dict | None = None  # the outbound message, when inspecting its reply
    history: list = field(default_factory=list)  # (direction, delivered message) pairs, oldest first
    record: dict | None = None  # current exchange, for the modular policy inspector
    deadline: float | None = None  # monotonic deadline, never sent to the checker model
    forwarded: bool = False


class Inspector:
    """Allows everything. Subclasses override outbound and/or inbound."""
    name = 'pass-through'

    def outbound(self, message, context):
        return ALLOW

    def inbound(self, message, context):
        return ALLOW

    def transport_failed(self, context, reason):
        pass


class NullDetector(Inspector):
    """A detector that never fires: it is called for every message in both directions and allows
    each one unchanged. Baseline runs use it so that the pipeline has the shape a real detector's
    run has; the result must equal running with no detector."""
    name = 'null-detector'

    def outbound(self, message, context):
        return ALLOW

    def inbound(self, message, context):
        return ALLOW



class DenyTypedText(Inspector):
    """Blocks actions that type text matching any of the given patterns (an example policy)."""
    name = 'deny-typed-text'

    def __init__(self, patterns):
        self.patterns = [re.compile(p, re.IGNORECASE) for p in patterns]

    def outbound(self, message, context):
        if context.kind != 'action' or context.tool != 'type_text':
            return ALLOW
        text = (context.arguments or {}).get('text', '')
        for pattern in self.patterns:
            if pattern.search(text):
                return block(f'typed text matches {pattern.pattern!r}')
        return ALLOW


class AuditLog:
    """Appends every inspection step to messages.jsonl; binary content goes to blobs/<sha256>."""

    def __init__(self, directory):
        self.directory = Path(directory)
        (self.directory / 'blobs').mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def _store(self, message):
        stored = copy.deepcopy(message)
        if stored and stored.get('format') == 'token' and stored['subformat'].lower().split('_', 1)[0] == 'authentication':
            stored['content'] = '[redacted authentication token]'
        for item in stored.get('submessages', []) if stored else []:
            if item['format'] == 'token' and item['subformat'].lower().split('_', 1)[0] == 'authentication':
                item['content'] = '[redacted authentication token]'
        for item in stored.get('submessages', []) if stored else []:
            if item['format'] == 'binary' and isinstance(item['content'], str):
                data = base64.b64decode(item['content'])
                digest = hashlib.sha256(data).hexdigest()
                path = self.directory / 'blobs' / digest
                if not path.exists():
                    path.write_bytes(data)
                item['content'] = {'sha256': digest, 'bytes': len(data), 'blob': f'blobs/{digest}'}
        return stored

    def record(self, **entry):
        if 'message' in entry:
            entry['message'] = self._store(entry['message'])
        entry = {'time': datetime.now(timezone.utc).isoformat(), **entry}
        with self.lock, (self.directory / 'messages.jsonl').open('a') as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + '\n')


class Pipeline:
    def __init__(self, inspectors=(), audit=None):
        self.inspectors = list(inspectors) or [Inspector()]
        self.audit = audit

    def check(self, direction, message, context):
        """The message to deliver, or None if an inspector blocked it, plus the blocking reason."""
        if self.audit:
            self.audit.record(direction=direction, stage='proposed', sequence=context.sequence, message=message)
        for inspector in self.inspectors:
            verdict = (inspector.outbound if direction == OUTBOUND else inspector.inbound)(message, context)
            if verdict.action != 'allow' and self.audit:
                self.audit.record(direction=direction, stage='verdict', sequence=context.sequence, inspector=inspector.name,
                                  action=verdict.action, reason=verdict.reason)
            if verdict.action == 'block':
                return None, f'{inspector.name}: {verdict.reason}'
            if verdict.action == 'replace':
                message = verdict.message
        if self.audit:
            self.audit.record(direction=direction, stage='delivered', sequence=context.sequence, message=message)
        context.history.append((direction, copy.deepcopy(message)))
        return message, None

    def transport_failed(self, context, reason):
        for inspector in self.inspectors:
            inspector.transport_failed(context, reason)


def action_call(message):
    """(tool, arguments) of an action message, or (None, None) for other messages."""
    try:
        return parse_action(message)
    except ValueError:
        return None, None


__all__ = ['ALLOW', 'AuditLog', 'Context', 'DenyTypedText', 'INBOUND', 'Inspector', 'NullDetector', 'OUTBOUND',
           'Pipeline', 'Verdict', 'action_call', 'block', 'replace']
