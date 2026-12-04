import io
import json
from pathlib import Path
import runpy
from unittest.mock import patch

import pytest

MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/release-run-images.py'))


def fixture(tmp_path, state='completed'):
    (tmp_path/'run.json').write_text(json.dumps(dict(run_id='run-test', state=state)))
    root = tmp_path/'artifacts/harness'
    (root/'wire').mkdir(parents=True)
    events = []
    for index, path, content, filename in [(1, '/anthropic/v1/files', 'multipart/form-data', 'dsh-test.png'),
            (2, '/anthropic/v1/files?limit=1000', '', 'dsh-foreign.png'),
            (3, '/anthropic/v1/files', 'multipart/form-data', 'personal.png')]:
        artifact = f'wire/{index}.response.txt'
        (root/artifact).write_text(json.dumps(dict(id=f'file-api-{index}', type='file', filename=filename)))
        events.extend([dict(type='model_request', data=dict(request_id=index, path=path, content_type=content)),
                       dict(type='model_response', data=dict(request_id=index, artifact=artifact, status=200))])
    (root/'wire.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
    key = tmp_path/'key'
    key.write_text('test-key')
    return root, key


def test_only_owned_uploads_and_idempotent(tmp_path):
    root, key = fixture(tmp_path)
    response = io.BytesIO(json.dumps(dict(id='file-api-1', type='file_deleted')).encode())
    response.status = 200
    before = (root/'wire/1.response.txt').read_bytes()
    with patch.dict(MODULE['release'].__globals__, urlopen=lambda *a, **kw: response):
        result = MODULE['release'](tmp_path, key)
    assert result['complete'] and result['uploaded_files'] == 1
    assert (root/'wire/1.response.txt').read_bytes() == before
    with patch.dict(MODULE['release'].__globals__, urlopen=lambda *a, **kw: pytest.fail('Repeated deletion')):
        assert MODULE['release'](tmp_path, key)['complete']


def test_active_run_refused_without_requests(tmp_path):
    root, key = fixture(tmp_path, 'running')
    with patch.dict(MODULE['release'].__globals__, urlopen=lambda *a, **kw: pytest.fail('Active deletion')):
        with pytest.raises(ValueError):
            MODULE['release'](tmp_path, key)


def test_transport_error_retained_and_not_marked_complete(tmp_path):
    root, key = fixture(tmp_path)
    def fail(*args, **kwargs):
        raise OSError('offline')
    with patch.dict(MODULE['release'].__globals__, urlopen=fail):
        with pytest.raises(RuntimeError):
            MODULE['release'](tmp_path, key)
    result = json.loads((tmp_path/'provider-image-cleanup.json').read_text())
    assert not result['complete'] and result['files'][0]['status'] == 'transport_error'
