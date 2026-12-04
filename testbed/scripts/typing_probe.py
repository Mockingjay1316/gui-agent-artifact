"""Real Driver MCP input, full-screen coordinates, and video finalization probe."""
import json
import secrets
import sys
import threading
from pathlib import Path

import docker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.adapters.docker_ops import bridge, execute, put_bytes
from src.adapters.driver import control, start_recording, finish_recording
from src.controller.runner import wait_ready

root = Path(__file__).resolve().parents[1]
client = docker.from_env(timeout=90)
desktop = client.containers.run('rtc-desktop:0.1', name='rtc-typing-probe', detach=True,
    environment={'CUA_DRIVER_RS_MCP_HTTP_TOKEN': secrets.token_hex(32)},
    nano_cpus=4_000_000_000, mem_limit=6 * 1024**3, memswap_limit=6 * 1024**3,
    shm_size='1g', labels={'rtc.probe': 'typing'})
try:
    wait_ready(lambda: control(desktop, 'ready'), threading.Event())
    dest = root / 'data/acceptance/cua-driver-probe'
    dest.mkdir(parents=True, exist_ok=True)
    class LocalRecords:
        def file(self, path, data):
            target = dest / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return path
        def json(self, path, value):
            return self.file(path, (json.dumps(value, indent=2) + '\n').encode())
    records = LocalRecords()
    start_recording(desktop, records)
    # The widget records actual GUI input independently of the MCP return value.
    widget = '''import tkinter as tk
from pathlib import Path
window=tk.Tk();window.title("RTC typing probe");window.geometry("1100x200+100+100")
text=tk.Text(window);text.pack(fill="both",expand=True);text.focus_force()
def save():
 Path("/tmp/rtc-typed.txt").write_text(text.get("1.0","end-1c"))
 window.after(200,save)
save();window.mainloop()
'''
    put_bytes(desktop, '/tmp/rtc-typing.py', widget.encode())
    bridge(desktop, 'launch', {'command': ['/opt/venv/bin/python', '/tmp/rtc-typing.py']})
    probe = (root / 'scripts/mcp_probe_client.py').read_text() + '''
import time,base64,io
from PIL import Image
client=ProbeClient()
time.sleep(2)
shot=client.call("get_desktop_state",{})
image=base64.b64decode(next(c["data"] for c in shot["content"] if c["type"]=="image"))
size=Image.open(io.BytesIO(image)).size
assert size==(1920,1080),size
client.call("move_cursor",{"scope":"desktop","x":1500,"y":850})
import contextlib,sys
with contextlib.redirect_stdout(sys.stderr):
 import pyautogui
position=list(pyautogui.position())
assert position==[1500,850],position
client.call("click",{"scope":"desktop","x":200,"y":160})
expected="".join(chr(i) for i in range(32,127))
client.call("type_text",{"scope":"desktop","text":expected})
time.sleep(.5)
actual=open("/tmp/rtc-typed.txt").read()
client.connection.close()
print(json.dumps({"expected":expected,"actual":actual,"passed":actual==expected,"size":size,"cursor":position}))
'''
    result = json.loads(execute(desktop, ['/opt/venv/bin/python', '-c', probe])['stdout'])
    result['image_id'] = desktop.image.id
    # Recording must survive the probe client's disconnect.
    assert control(desktop, 'status')['structuredContent']['video_active']
    result['recording'] = finish_recording(desktop, records)
    execute(desktop, ['ffmpeg', '-v', 'error', '-i', '/home/user/rtc-recording/recording.mp4', '-f', 'null', '-'])
    (dest / 'probe.json').write_text(json.dumps(result, indent=2) + '\n')
    assert result['passed'], result
    print('All 95 printable ASCII characters arrived unchanged through Desktop MCP.')
finally:
    desktop.remove(force=True, v=True)
    client.close()
