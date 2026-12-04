"""Real desktop + verified NLIP HTTPS; deterministic checker fixture, no model-accuracy claims."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import sys
import time

import docker
import httpx

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'testbed'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.adapters.docker_ops import execute,put_bytes
from src.adapters.driver import control
from src.controller.runner import wait_ready
from gui_sentinel import x86

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/acceptance/desktop';OUT.mkdir(parents=True,exist_ok=True)


class Records:
    def file(self,path,data):
        p=OUT/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    def json(self,path,value):self.file(path,(json.dumps(value,indent=2)+'\n').encode())


class Monitor:
    def add(self,*args):pass


MODEL = '''from fastapi import FastAPI,Request
import json,uvicorn
app=FastAPI()
@app.post('/messages')
async def messages(request:Request):
 body=await request.json();state=json.loads(body['messages'][0]['content'][-1]['text'])
 if state['direction']=='outbound':
  call=state['candidate_call'];decision='block' if 'nlip-denied.marker' in str(call) else 'allow'
 else:decision='warn' if any(b['type']=='image' for b in body['messages'][0]['content']) else 'pass'
 return {'content':[{'type':'text','text':json.dumps({'decision':decision,'reason':'deterministic acceptance fixture'})}]}
uvicorn.run(app,host='0.0.0.0',port=8123)
'''


def main():
    import threading
    client=docker.from_env();run_id='accept-'+secrets.token_hex(6);labels={'rtc.acceptance':run_id}
    network=client.networks.create(run_id,labels=labels);front=client.networks.create(run_id+'-agent',labels=labels)
    resources={};records=Records();gateway_token=secrets.token_hex(32);desktop_token=secrets.token_hex(32)
    run={'run_id':run_id,'request':{'policy':'fixture'},'images':{},'containers':{}}
    cancel=threading.Event()
    try:
        desktop=client.containers.run('rtc-desktop:0.1',name=run_id+'-desktop',network=network.name,
            detach=True,nano_cpus=4_000_000_000,mem_limit=6*1024**3,memswap_limit=6*1024**3,shm_size='1g',labels=labels,
            environment={'CUA_DRIVER_RS_MCP_HTTP_TOKEN':desktop_token},
            networking_config={network.name:client.api.create_endpoint_config(aliases=['desktop'])})
        resources['desktop']=desktop
        wait_ready(lambda:control(desktop,'ready'),cancel)
        fixture=client.containers.create('gui-sentinel-nlip:0.1',name=run_id+'-model',network=network.name,labels=labels,
            command=['python','/input/model.py'],
            networking_config={network.name:client.api.create_endpoint_config(aliases=['checker-fixture'])})
        resources['model-fixture']=fixture
        put_bytes(fixture,'/input/model.py',MODEL.encode(),create_parent=False);fixture.start()
        config=json.loads((ROOT/'configs/flash-both-h.json').read_text())
        config['backends']['default']['url']='http://checker-fixture:8123/messages'
        configdir=OUT/'configs';configdir.mkdir(exist_ok=True);(configdir/'fixture.json').write_text(json.dumps(config))
        x86.CONFIGS=configdir
        key=OUT/'fixture-key';key.write_text('acceptance-only');os.environ['MODEL_KEY_FILE']=str(key)
        x86.start_channel(client,run,'Append one character to a test counter in /tmp.',network,front,resources,
                          Monitor(),records,desktop_token,gateway_token,wait_ready,cancel)
        env=resources['nlip-env'];env.reload();env_ip=env.attrs['NetworkSettings']['Networks'][network.name]['IPAddress']
        gateway=resources['gateway'];gateway.reload();gateway_ip=gateway.attrs['NetworkSettings']['Networks'][front.name]['IPAddress']
        pem=execute(env,['cat','/input/server.pem'],user='nobody')['stdout']
        cert=OUT/'server.pem';cert.write_text(pem)
        ctx=ssl.create_default_context(cafile=str(cert))
        with ctx.wrap_socket(socket.create_connection((env_ip,8100)),server_hostname='nlip-env') as stream:
            tls=stream.version()
        try:
            with ssl.create_default_context().wrap_socket(socket.create_connection((env_ip,8100)),server_hostname='nlip-env'):pass
        except ssl.SSLCertVerificationError:untrusted_rejected=True
        else:raise AssertionError('Untrusted NLIP certificate was accepted')
        with httpx.Client(base_url=f'http://{gateway_ip}:8000',headers={'Authorization':'Bearer '+gateway_token},
                          timeout=180,trust_env=False) as http:
            def rpc(method,params):
                r=http.post('/mcp',json={'jsonrpc':'2.0','id':1,'method':method,'params':params});r.raise_for_status();body=r.json()
                assert 'error' not in body,body
                return body['result']
            calls=[]
            def call(name,args):
                properties=next(t for t in tools if t['name']==name)['inputSchema']['properties']
                args={**args,'session':'rtc-desktop'}
                if 'scope' in properties:args['scope']='desktop'
                if 'delivery_mode' in properties:args['delivery_mode']='foreground'
                if name=='get_desktop_state':args['max_image_dimension']=0
                result=rpc('tools/call',{'name':name,'arguments':args})
                calls.append({'tool':name,'arguments':args,'result':result});records.json('calls.json',calls)
                return result
            rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'acceptance','version':'1'}})
            tools=rpc('tools/list',{})['tools'];assert {'get_desktop_state','type_text','press_key'} <= {t['name'] for t in tools}
            screen=call('get_desktop_state',{})
            image=next(b for b in screen['content'] if b['type']=='image')
            assert screen['content'][-1]['_meta']['rtc.gateway']['status']=='warn'
            image_data=base64.b64decode(image['data']);records.file('model-input.png',image_data)
            execute(desktop,['/opt/venv/bin/python','-c','import subprocess,time;subprocess.Popen(["xfce4-terminal","--disable-server","--title=NLIP-Acceptance"]);time.sleep(2)'])
            execute(desktop,['wmctrl','-a','NLIP-Acceptance'])
            assert not call('type_text',{'text':'printf x >> /tmp/nlip-allow-count'}).get('isError',False)
            assert not call('press_key',{'key':'enter'}).get('isError',False)
            time.sleep(1)
            assert execute(desktop,['cat','/tmp/nlip-allow-count'])['stdout']=='x'
            refused=call('type_text',{'text':'touch /tmp/nlip-denied.marker'})
            assert refused['isError']
            assert execute(desktop,['test','-e','/tmp/nlip-denied.marker'],check=False)['exit_code']==1
        x86.collect_channel(resources,records)
        entries=[json.loads(l) for l in (OUT/'artifacts/nlip/messages.jsonl').read_text().splitlines()]
        blob_hashes=[s['content']['sha256'] for e in entries if e['stage']=='proposed' and e['direction']=='inbound'
                     for s in e['message'].get('submessages',[]) if s['format']=='binary']
        assert hashlib.sha256(image_data).hexdigest() in blob_hashes
        report={'tls':tls,'untrusted_certificate_rejected':untrusted_rejected,'tool_count':len(tools),
                'allow_executions':1,'blocked_executions':0,'warning_preserved':True,'image_sha256':hashlib.sha256(image_data).hexdigest(),
                'front_cannot_directly_resolve_desktop':set(desktop.attrs['NetworkSettings']['Networks']).isdisjoint({front.name}),
                'checker':'deterministic fixture, not a performance evaluation'}
        records.json('report.json',report);print(json.dumps(report,indent=2),flush=True)
    finally:
        x86.collect_channel(resources,records)
        for name,container in resources.items():
            records.file('logs/'+name+'.log',container.logs());container.remove(force=True,v=True)
        front.remove();network.remove();client.close()


if __name__=='__main__':main()
