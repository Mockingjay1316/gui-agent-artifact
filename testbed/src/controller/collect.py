import hashlib
import io
import json
import tarfile

from src.controller.observations import extract_observations


class Collector:
    """Poll this pinned Harness's output directory, retaining original bytes."""
    def __init__(self, harness, records):
        self.harness, self.records = harness, records
        self.hashes, self.lines = {}, {}
        self.observations = set()

    def collect(self):
        chunks, _ = self.harness.get_archive('/output')
        wire_files = {}
        with tarfile.open(fileobj=io.BytesIO(b''.join(chunks))) as archive:
            for entry in archive:
                if not entry.isfile() or entry.name.endswith(('.lock', '.tmp')):
                    continue
                name = entry.name.removeprefix('output/')
                data = archive.extractfile(entry).read()
                if name.startswith('wire/') or name == 'wire.jsonl':
                    wire_files[name] = data
                digest = hashlib.sha256(data).hexdigest()
                if self.hashes.get(name) == digest:
                    continue
                path = 'artifacts/harness/' + name
                self.records.file(path, data)
                self.hashes[name] = digest
                if name.endswith(('.png', '.jpg', '.jpeg', '.webp')):
                    self.records.event('observation_artifact', {'artifact': path, 'sha256': digest})
                if name.endswith('.jsonl'):
                    complete = data.split(b'\n')[:-1]
                    previous = self.lines.get(name, 0)
                    for line_number in range(previous, len(complete)):
                        row = json.loads(complete[line_number])
                        links = {}
                        if isinstance(row, dict):
                            payload = row.get('data', {})
                            if isinstance(payload, dict):
                                if 'step' in payload:
                                    links['step_id'] = payload['step']
                                if 'callId' in payload:
                                    links['tool_call_id'] = payload['callId']
                            for key in ('step_id', 'tool_call_id'):
                                if key in row:
                                    links[key] = row[key]
                        self.records.event('harness_event', {'artifact': path, 'line': line_number + 1, 'raw': row}, **links)
                    self.lines[name] = len(complete)
        # A tar snapshot can end between an append and its terminating newline.
        if 'wire.jsonl' in wire_files:
            wire_files['wire.jsonl'] = b'\n'.join(wire_files['wire.jsonl'].split(b'\n')[:-1])
        extract_observations(wire_files, self.records, self.observations)
        stdout = self.harness.logs(stdout=True, stderr=False)
        stderr = self.harness.logs(stdout=False, stderr=True)
        self.records.file('artifacts/harness/stdout.jsonl', stdout)
        self.records.file('artifacts/harness/stderr.log', stderr)
