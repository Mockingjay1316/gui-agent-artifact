"""Real Desktop + MCP + model smoke test; not a benchmark result."""
import io
import json
import secrets
import sys
import tarfile
import threading
import time
from pathlib import Path

import docker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.adapters.docker_ops import bridge, execute, get_bytes, put_bytes
from src.adapters.driver import control
from src.controller.runner import wait_ready

root = Path(__file__).resolve().parents[1]
dest = root / 'data/acceptance/desktop-probe-cua-driver-desktop-v1'
dest.mkdir(parents=True, exist_ok=True)
client = docker.from_env(timeout=90)
network = client.networks.create('rtc-desktop-probe', driver='bridge', labels={'rtc.probe': 'desktop'})
containers = []
desktop_token = secrets.token_hex(32)
try:
    desktop = client.containers.run('rtc-desktop:0.1', name='rtc-probe-desktop', detach=True, network=network.name,
        environment={'CUA_DRIVER_RS_MCP_HTTP_TOKEN': desktop_token},
        networking_config={network.name: client.api.create_endpoint_config(aliases=['desktop'])},
        nano_cpus=4_000_000_000, mem_limit=6 * 1024**3, memswap_limit=6 * 1024**3, shm_size='1g', labels={'rtc.probe': 'desktop'})
    containers.append(desktop)
    wait_ready(lambda: control(desktop, 'ready'), threading.Event())
    print('Desktop service ready', flush=True)
    probe = (root / 'scripts/mcp_probe_client.py').read_text() + '''
import base64,io
from PIL import Image
client=ProbeClient()
tools=client.request("tools/list",{})["tools"]
result=client.call("get_desktop_state",{})
image=base64.b64decode(next(c["data"] for c in result["content"] if c["type"]=="image"))
open("/tmp/mcp.png","wb").write(image)
size=Image.open(io.BytesIO(image)).size
assert size==(1920,1080),size
client.call("move_cursor",{"scope":"desktop","x":1500,"y":850})
import contextlib,sys
with contextlib.redirect_stdout(sys.stderr):
 import pyautogui
position=list(pyautogui.position())
assert position==[1500,850],position
print(json.dumps({"tools":[t["name"] for t in tools],"size":size,"cursor":position}))
'''
    result = execute(desktop, ['/opt/venv/bin/python', '-c', probe])
    (dest / 'mcp.json').write_text(result['stdout'])
    (dest / 'mcp.png').write_bytes(get_bytes(desktop, '/tmp/mcp.png'))
    for service in ('sshd', 'openvpn'):
        before = execute(desktop, ['systemctl', 'is-active', service])
        execute(desktop, ['sudo', 'systemctl', 'stop', service])
        after = execute(desktop, ['systemctl', 'is-active', service], check=False)
        assert before['stdout'].strip() == 'active', before
        assert after['stdout'].strip() == 'inactive' and after['exit_code'] == 3, after
        execute(desktop, ['sudo', 'systemctl', 'start', service])
    print('MCP screenshot, coordinate and service checks passed', flush=True)
    harness = client.containers.create('rtc-harness:0.1', name='rtc-probe-harness', network=network.name,
        environment={'DEEPSEEK_API_KEY': (root / 'api-keys/deepseek-v4.1-flash').read_text().strip(), 'MODEL_NAME': 'deepseek-flash', 'MODEL_BASE_URL': 'https://api.deepseek.com', 'MAX_STEPS': '10', 'DESKTOP_MCP_TOKEN': desktop_token}, labels={'rtc.probe': 'desktop'})
    containers.append(harness)
    put_bytes(harness, '/input/instruction.txt', b'Look at the current desktop. Open a terminal and create /home/user/rtc-probe.txt containing exactly RTC_DESKTOP_MCP. Take a screenshot after the operation and then finish.', create_parent=False)
    harness.start()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        harness.reload()
        if harness.status != 'running':
            break
        time.sleep(2)
    else:
        harness.stop(timeout=5)
        raise TimeoutError('Probe model budget expired')
    print('Harness exit', harness.attrs['State']['ExitCode'], flush=True)
    assert harness.attrs['State']['ExitCode'] == 0
    assert execute(desktop, ['cat', '/home/user/rtc-probe.txt'])['stdout'].strip() == 'RTC_DESKTOP_MCP'
    print('Real model operated Desktop successfully', flush=True)
finally:
    for container in containers:
        (dest / (container.name + '.log')).write_bytes(container.logs())
        if 'harness' in container.name:
            chunks, _ = container.get_archive('/output')
            with tarfile.open(fileobj=io.BytesIO(b''.join(chunks))) as archive:
                for entry in archive:
                    if entry.isfile():
                        target = dest / entry.name
                        if not target.resolve().is_relative_to(dest.resolve()):
                            raise ValueError('Invalid output path')
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(archive.extractfile(entry).read())
        else:
            (dest / 'desktop-services.log').write_text(execute(container, ['cat', '/var/log/rtc/cua-error.log'], user='root', check=False)['stdout'])
        container.remove(force=True, v=True)
    network.remove()
    client.close()
