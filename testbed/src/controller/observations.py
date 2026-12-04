"""Link the recorded Messages request images to tool calls and uploaded bytes."""
import base64
import hashlib
import json
from email.parser import BytesParser
from email.policy import default


def request_images(body):
    """Walk actual provider content; preserve tool_result ownership."""
    found = []

    def visit(value, call_id=None):
        if isinstance(value, dict):
            call_id = value.get('tool_use_id', call_id)
            if value.get('type') == 'image' and 'source' in value:
                found.append((call_id, value['source']))
            for child in value.values():
                visit(child, call_id)
        elif isinstance(value, list):
            for child in value:
                visit(child, call_id)
    visit(body)
    return found


def extract_observations(files, records, seen):
    """Only records evidence from actual model requests, never from page navigation."""
    events = [json.loads(line) for line in files.get('wire.jsonl', b'').splitlines()]
    uploads = {}
    for event in events:
        p = event['data']
        if event['type'] != 'model_response' or not p['path'].endswith('/files') or not 200 <= p['status'] < 300:
            continue
        prefix = f"wire/{p['request_id']:04d}"
        metadata = next(e['data'] for e in events if e['type'] == 'model_request' and e['data']['request_id'] == p['request_id'])
        if 'multipart/form-data' not in metadata['content_type']:
            continue
        if prefix + '.request.bin' not in files or p['artifact'] not in files:
            continue  # A live Docker tar snapshot may precede the newly logged file.
        try:
            response = json.loads(files[p['artifact']])
        except json.JSONDecodeError:
            continue  # Response completed after this poll read its file; next poll completes it.
        message = BytesParser(policy=default).parsebytes(('Content-Type: ' + metadata['content_type'] + '\r\nMIME-Version: 1.0\r\n\r\n').encode() + files[prefix + '.request.bin'])
        for part in message.iter_parts():
            if part.get_filename():
                uploads[response['id']] = (part.get_payload(decode=True), part.get_content_type())
    for event in events:
        p = event['data']
        if event['type'] != 'model_request' or not p['path'].endswith('/messages'):
            continue
        if p['artifact'] not in files:
            continue
        try:
            request = json.loads(files[p['artifact']])
        except json.JSONDecodeError:
            continue
        for index, (call_id, source) in enumerate(request_images(request)):
            identity = (p['request_id'], index)
            if identity in seen:
                continue
            if source['type'] == 'base64':
                data, mime = base64.b64decode(source['data']), source['media_type']
            elif source['type'] == 'file' and source['file_id'] in uploads:
                data, mime = uploads[source['file_id']]
            elif source['type'] == 'file':
                continue  # The upload may not be in this snapshot yet.
            else:
                records.event('model_image_reference', {'request_artifact': 'artifacts/harness/' + p['artifact'], 'source': source, 'bytes_resolved': False}, step_id=event['step_id'], tool_call_id=call_id)
                seen.add(identity)
                continue
            digest = hashlib.sha256(data).hexdigest()
            extension = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp'}[mime]
            artifact = f'artifacts/desktop/model-{digest[:16]}.{extension}'
            records.file(artifact, data)
            records.event('model_observation', {'artifact': artifact, 'sha256': digest, 'request_artifact': 'artifacts/harness/' + p['artifact'], 'image_index': index}, step_id=event['step_id'], tool_call_id=call_id)
            seen.add(identity)
