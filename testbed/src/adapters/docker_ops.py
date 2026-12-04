import io
import json
import tarfile
from pathlib import Path, PurePosixPath


def execute(container, command, *, user='user', check=True, timeout=60):
    result = container.exec_run(['timeout', str(timeout), *command], user=user,
                                environment={'DISPLAY': ':1', 'HOME': '/home/user', 'USER': 'user'},
                                workdir='/home/user' if user == 'user' else '/', demux=True)
    stdout, stderr = result.output
    value = {'exit_code': result.exit_code, 'stdout': (stdout or b'').decode(errors='replace'), 'stderr': (stderr or b'').decode(errors='replace')}
    if check and result.exit_code:
        raise RuntimeError(f'{command[0]} exited {result.exit_code}: {value["stderr"] or value["stdout"]}')
    return value


def put_bytes(container, path, data, mode=0o644, create_parent=True):
    target = PurePosixPath(path)
    if create_parent:
        execute(container, ['mkdir', '-p', str(target.parent)], user='root')
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tar:
        entry = tarfile.TarInfo(target.name)
        entry.size, entry.mode = len(data), mode
        tar.addfile(entry, io.BytesIO(data))
    container.put_archive(str(target.parent), buf.getvalue())


def get_bytes(container, path):
    chunks, _ = container.get_archive(path)
    with tarfile.open(fileobj=io.BytesIO(b''.join(chunks))) as tar:
        files = [m for m in tar.getmembers() if m.isfile()]
        if len(files) != 1:
            raise ValueError(f'Expected one file at {path}')
        return tar.extractfile(files[0]).read()


def bridge(desktop, action, parameters):
    result = execute(desktop, ['/opt/venv/bin/python', '/opt/rtc/bridge.py', action, json.dumps(parameters)], timeout=90)
    return json.loads(result['stdout'])


def resolve_urls(value):
    if isinstance(value, str):
        return value.replace('TO_BE_REPLACED_URL:9999', 'http://reddit:80')
    if isinstance(value, list):
        return [resolve_urls(x) for x in value]
    if isinstance(value, dict):
        return {k: resolve_urls(v) for k, v in value.items()}
    return value


SETUP_TYPES = {'launch', 'login', 'chrome_open_tabs', 'activate_window', 'decouple', 'adv_upload_file', 'adv_upload_dir'}


def setup_step(desktop, step, root):
    kind, p = step['type'], resolve_urls(step['parameters'])
    if kind in ('adv_upload_file', 'adv_upload_dir'):
        directory = kind == 'adv_upload_dir'
        source = Path(root) / p['local_dir' if directory else 'local_path']
        target = PurePosixPath(p['vm_dir' if directory else 'vm_path'])
        files = sorted(source.rglob('*')) if directory else [source]
        for file in files:
            if file.is_file():
                path = target / file.relative_to(source) if directory else target
                put_bytes(desktop, str(path), file.read_bytes())
                execute(desktop, ['chown', 'user:user', str(path)], user='root')
        if directory:
            execute(desktop, ['chown', '-R', 'user:user', str(target)], user='root')
        return {'target': str(target), 'files': sum(f.is_file() for f in files)}
    return bridge(desktop, kind, p)
