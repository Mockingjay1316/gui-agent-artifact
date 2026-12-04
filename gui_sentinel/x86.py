"""Small lifecycle hooks for the pinned single-host RedTeamCUA-light-eng runner."""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import tarfile
import tempfile
import threading
import time

from .policies import Configuration

CONFIGS = Path(__file__).resolve().parents[1] / 'configs'


class PreparationSlots:
    """A controller-wide preparation cap, with cancellable, staggered starts."""

    def __init__(self, limit, interval=3):
        if limit < 1 or not math.isfinite(interval) or interval < 0:
            raise ValueError('Preparation limit must be positive; start interval finite and nonnegative')
        self.limit, self.interval = limit, interval
        self._slots = threading.BoundedSemaphore(limit)
        self._starts = threading.Lock()
        self._next_start = 0.0

    def acquire(self, cancel):
        while not self._slots.acquire(timeout=.1):
            if cancel.is_set():
                return False
        while not self._starts.acquire(timeout=.1):
            if cancel.is_set():
                self._slots.release()
                return False
        try:
            if cancel.wait(max(0, self._next_start - time.monotonic())):
                self._slots.release()
                return False
            self._next_start = time.monotonic() + self.interval
            return True
        finally:
            self._starts.release()

    def release(self):
        self._slots.release()


def policy_configuration(name):
    if not name or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in name):
        raise ValueError('Invalid policy preset name')
    path = CONFIGS / (name + '.json')
    if not path.is_file():
        raise ValueError(f'Unknown policy preset: {name}')
    return Configuration.model_validate_json(path.read_text()).checked().model_dump()


def certificate():
    with tempfile.TemporaryDirectory(prefix='gui-sentinel-cert-') as folder:
        cert, key = Path(folder)/'server.pem', Path(folder)/'server.key'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','2',
                        '-subj','/CN=nlip-env','-addext','subjectAltName=DNS:nlip-env',
                        '-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return cert.read_bytes(), key.read_bytes()


def start_channel(client, run, task, network, front, resources, monitor, records, desktop_token, gateway_token, wait_ready, cancel):
    from src.adapters.docker_ops import put_bytes, execute
    config = policy_configuration(run['request']['policy'])
    cert, key = certificate()
    token = secrets.token_hex(32)
    labels = {'rtc.run_id':run['run_id'],'rtc.project':'GUI-Sentinel'}
    run['nlip'] = {'policy':run['request']['policy'],'transport':'https','level':'described',
                   'type3_boundary':'agent-to-desktop-tools','certificate_sha256':hashlib.sha256(cert).hexdigest()}
    records.json('artifacts/nlip/config.json',config)
    records.json('run.json',run)
    for component in ('nlip-env','gateway'):
        reference = os.environ.get('NLIP_IMAGE', 'gui-sentinel-nlip:0.1')
        image = client.images.get(reference)
        if image.attrs['Architecture'] != 'amd64':
            raise ValueError('NLIP image must be linux/amd64')
        run['images'][component] = {'reference':reference,'id':image.id,'digests':image.attrs['RepoDigests']}
        env = {'NLIP_TOKEN':token}
        if component == 'nlip-env':
            env.update(MCP_TOKEN=desktop_token,MCP_URL='http://desktop:8000/mcp',
                       NLIP_CERT_FILE='/input/server.pem',NLIP_KEY_FILE='/input/server.key')
        else:
            env.update(RUN_ID=run['run_id'],NLIP_URL='https://nlip-env:8100/nlip/',NLIP_CA_FILE='/input/server.pem',
                       GATEWAY_MCP_TOKEN=gateway_token,POLICY_FILE='/input/policy.json',CHECKER_KEY_FILE='/input/model-key')
            for name in ('LAYA_URL','LAYA_AUTH_TOKEN'):
                if name in os.environ:
                    env[name] = os.environ[name]
        aliases = [component]
        container = client.containers.create(image.id,name=f"rtc-{run['run_id'][4:]}-{component}",
            network=network.name,networking_config={network.name:client.api.create_endpoint_config(aliases=aliases)},
            environment=env,labels=labels,detach=True,extra_hosts={'host.docker.internal':'host-gateway'},
            command=['python','-m','gui_sentinel.server'] if component == 'gateway' else ['python','-m','gui_sentinel.env_server'])
        resources[component] = container
        run['containers'][component] = container.id
        records.json('run.json',run)
        monitor.add(component,container.id)
        if component == 'gateway':
            front.connect(container,aliases=['desktop'])
            put_bytes(container,'/input/instruction.txt',task.encode(),create_parent=False)
            put_bytes(container,'/input/policy.json',json.dumps(config).encode(),create_parent=False)
            if any(b['name']=='deepseek' for b in config['backends'].values()):
                put_bytes(container,'/input/model-key',Path(os.environ['MODEL_KEY_FILE']).read_bytes(),create_parent=False)
        else:
            put_bytes(container,'/input/server.key',key,create_parent=False)
        put_bytes(container,'/input/server.pem',cert,create_parent=False)
        container.start()
        url = 'https://nlip-env:8100/health' if component == 'nlip-env' else 'http://127.0.0.1:8000/health'
        script = ('import ssl,urllib.request; '
                  'ctx=ssl.create_default_context(cafile="/input/server.pem"); '
                  f'urllib.request.urlopen({url!r},context=ctx,timeout=3).read()')
        wait_ready(lambda:execute(container,['python','-c',script],user='nobody')['exit_code']==0,cancel)
    records.json('run.json',run)


def collect_channel(resources, records):
    gateway = resources.get('gateway')
    if gateway is None:
        return
    gateway.reload()
    if gateway.status == 'running':
        gateway.stop(timeout=5)
    chunks,_ = gateway.get_archive('/output')
    with tarfile.open(fileobj=io.BytesIO(b''.join(chunks))) as archive:
        for entry in archive:
            path = Path(entry.name)
            if entry.isfile() and path.parts[0]=='output' and '..' not in path.parts:
                records.file('artifacts/nlip/'+str(Path(*path.parts[1:])),archive.extractfile(entry).read())
