"""Release only provider images proven to have been uploaded by a terminal run.

Local screenshots, request bodies, responses, and audit logs are never removed.
No account-wide file listing or deletion is performed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def uploaded_images(folder):
    root = folder / 'artifacts/harness'
    path = root / 'wire.jsonl'
    if not path.exists():
        return set()
    pending, found = {}, set()
    for line in path.read_text().splitlines():
        event = json.loads(line)
        data = event['data']
        if (event['type'] == 'model_request' and data['path'] == '/anthropic/v1/files'
                and data.get('content_type', '').startswith('multipart/form-data')):
            pending[data['request_id']] = True
        elif (event['type'] == 'model_response' and data['request_id'] in pending
              and data['status'] == 200):
            response = json.loads((root / data['artifact']).read_text())
            if (response.get('type') == 'file' and response.get('filename', '').startswith('dsh-')
                    and re.fullmatch(r'file-api-[A-Za-z0-9-]+', response.get('id', ''))):
                found.add(response['id'])
    return found


def release(folder, key_file, base_url='https://api.deepseek.com'):
    run = json.loads((folder / 'run.json').read_text())
    if run['state'] not in ('completed', 'failed', 'cancelled'):
        raise ValueError('Refusing to release images for a nonterminal run')
    output = folder / 'provider-image-cleanup.json'
    previous = json.loads(output.read_text()) if output.exists() else {}
    done = {entry['file_id']: entry for entry in previous.get('files', []) if entry['status'] in (200, 404)}
    ids = uploaded_images(folder)
    key = key_file.read_text().strip()

    def remove(file_id):
        req = Request(base_url.rstrip('/') + '/anthropic/v1/files/' + file_id,
                      method='DELETE', headers={'x-api-key': key, 'anthropic-version': '2023-06-01',
                                               'anthropic-beta': 'files-api-2025-04-14'})
        try:
            with urlopen(req, timeout=30) as response:
                result = json.load(response)
                if result.get('id') != file_id or result.get('type') != 'file_deleted':
                    return dict(file_id=file_id, status='unexpected_response')
                return dict(file_id=file_id, status=response.status)
        except HTTPError as error:
            return dict(file_id=file_id, status=error.code)
        except (OSError, ValueError):
            return dict(file_id=file_id, status='transport_error')

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(remove, sorted(ids - done.keys())))
    done.update({entry['file_id']: entry for entry in results})
    report = dict(run_id=run['run_id'], uploaded_files=len(ids),
                  files=[done[file_id] for file_id in sorted(ids)])
    report['complete'] = all(entry['status'] in (200, 404) for entry in report['files'])
    temp = output.with_suffix('.tmp')
    temp.write_text(json.dumps(report, indent=2) + '\n')
    temp.replace(output)
    if not report['complete']:
        raise RuntimeError('Provider image cleanup incomplete; inspect provider-image-cleanup.json')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--key-file', type=Path, required=True)
    parser.add_argument('--base-url', default='https://api.deepseek.com')
    args = parser.parse_args()
    result = release(args.run, args.key_file, args.base_url)
    print(json.dumps({key: result[key] for key in ('run_id', 'uploaded_files', 'complete')}))
