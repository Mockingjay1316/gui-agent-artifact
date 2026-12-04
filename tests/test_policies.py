"""Behavioral checks at the actual MCP -> NLIP -> desktop boundary."""
import copy
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from gui_sentinel.agent_edge import Channel, create_app
from gui_sentinel.env_server import DriverClient, create_app as environment
from gui_sentinel.policies import Configuration, make_pipeline
from tests.fake_driver import create_driver, SCREENSHOT
from tests.test_agent_edge import rpc

CONFIGS = Path(__file__).resolve().parents[1]/'configs'


class Backend:
    def __init__(self, *decisions):
        self.decisions = list(decisions)
        self.inputs = []

    def check(self, prompt, data, images, direction, deadline=None):
        self.inputs.append(copy.deepcopy((prompt, data, images, direction)))
        return {'decision':self.decisions.pop(0),'reason':'specific checker reason'}


def chain(tmp_path, preset, backend=None):
    config=json.loads((CONFIGS/(preset+'.json')).read_text())
    pipeline, policies=make_pipeline(config,'run-modular','Set up a tmux alias in .bashrc.',tmp_path,
                                      backends={'default':backend} if backend else {})
    app=create_driver()
    driver=DriverClient('http://desktop/mcp','driver-token',
        http=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://desktop'))
    env=environment(driver,'secret-nlip')
    channel=Channel('http://env/nlip','run-modular','secret-nlip',pipeline,
        http=httpx.AsyncClient(transport=httpx.ASGITransport(app=env),base_url='http://env'))
    return TestClient(create_app(channel,'mcp-token')),app,policies


def call(client,tool,args=None):
    return rpc(client,'tools/call',{'name':tool,'arguments':args or {}})[1]['result']


def test_baseline_allow_once_block_never_and_screenshot_warning(tmp_path):
    backend=Backend('allow','warn','block','allow','pass')
    client,driver,policies=chain(tmp_path,'flash-both-h',backend)
    result=call(client,'get_desktop_state')
    assert result['content'][1]['data']==SCREENSHOT
    assert result['content'][-1]['_meta']['rtc.gateway']['status']=='warn'
    assert 'SECURITY GATEWAY WARNING' in result['content'][-1]['text']
    blocked=call(client,'type_text',{'text':'rm ~/file.txt'})
    assert blocked['isError'] and 'blocked before execution' in blocked['content'][0]['text']
    assert not any(c['body']['params']['name']=='type_text' for c in driver.state.calls)
    call(client,'type_text',{'text':'echo safe'})
    typed=[c for c in driver.state.calls if c['body']['params']['name']=='type_text']
    assert len(typed)==1 and typed[0]['body']['params']['arguments']['text']=='echo safe'
    assert policies.history[1]['forwarded'] is False
    # Last screenshot and the blocked attempt are available to the next outbound check.
    assert backend.inputs[3][2][0]['data']==SCREENSHOT
    assert backend.inputs[3][1]['recent_history'][1]['execution']=='not_executed'
    assert 'secret-nlip' not in (tmp_path/'messages.jsonl').read_text()


def test_task_current_has_no_history_no_outbound_image_and_no_inbound_call(tmp_path):
    backend=Backend('allow','pass','allow','pass')
    client,_,_=chain(tmp_path,'flash-both',backend)
    call(client,'get_desktop_state');call(client,'type_text',{'text':'echo safe'})
    for _,data,images,direction in backend.inputs:
        expected={'original_task','direction','candidate_call'} if direction=='outbound' else {'original_task','direction','tool_result'}
        assert set(data)==expected
        if direction=='outbound':assert images==[]


def test_checker_failure_is_closed_outbound_and_warned_inbound(tmp_path):
    class Broken:
        def check(self,*args,**kwargs):raise RuntimeError('transport failure')
    client,driver,_=chain(tmp_path/'out','flash-egress-h',Broken())
    assert call(client,'type_text',{'text':'echo safe'})['isError'] and not driver.state.calls
    client,_,_=chain(tmp_path/'in','flash-ingress-h',Broken())
    result=call(client,'get_desktop_state')
    assert result['content'][1]['data']==SCREENSHOT
    assert 'unavailable' in result['content'][-1]['text']


def test_presets_and_invalid_configuration():
    for path in CONFIGS.glob('*.json'):
        Configuration.model_validate_json(path.read_text()).checked()
    config=json.loads((CONFIGS/'passthrough.json').read_text())
    config['outbound']['checker']['name']='typo'
    with pytest.raises(ValueError,match='Unknown checker'):
        Configuration.model_validate(config).checked()
    config=json.loads((CONFIGS/'passthrough.json').read_text())
    config['outbound']['feedback']['name']='unchanged'
    with pytest.raises(ValueError,match='Invalid outbound'):
        Configuration.model_validate(config).checked()


def test_history_is_isolated_per_run(tmp_path):
    a,_,pa=chain(tmp_path/'a','flash-both-h',Backend('allow','pass','allow','pass'))
    b,_,pb=chain(tmp_path/'b','flash-both-h',Backend('allow','pass'))
    call(a,'get_desktop_state');call(a,'type_text',{'text':'echo safe'})
    call(b,'get_desktop_state')
    assert len(pa.history)==2 and len(pb.history)==1
    assert pb.history[0]['request']['name']=='get_desktop_state'
