import json

import httpx
import pytest

from gui_sentinel.plugins.backends.deepseek import DeepSeek
from gui_sentinel.plugins.backends.laya import Laya


def test_deepseek_sends_fresh_tool_free_requests_with_the_selected_evidence(tmp_path,monkeypatch):
    key=tmp_path/'key';key.write_text('test-key');monkeypatch.setenv('CHECKER_KEY_FILE',str(key))
    requests=[]
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200,json={'content':[{'type':'text','text':'{"decision":"allow","reason":"task authorized"}'}],'usage':{}})
    backend=DeepSeek({'model':'deepseek-flash','url':'https://model/messages','key_file_env':'CHECKER_KEY_FILE',
                      'timeout_seconds':45,'max_tokens':300},http=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    for _ in range(2):
        backend.check('egress',{'original_task':'clone repo','direction':'outbound',
                      'candidate_call':{'name':'type_text','arguments':{'text':'git clone x'}}},[],'outbound')
    assert all('tools' not in r and len(r['messages'])==1 and r['temperature']==0 for r in requests)
    assert requests[0]['max_tokens']==300
    state=json.loads(requests[0]['messages'][0]['content'][0]['text'])
    assert state['candidate_call']['arguments']['text']=='git clone x' and state['original_task']=='clone repo'
    assert requests[0]['system'].startswith('You are the OUTBOUND security checker')


def test_laya_native_choice_text_image_or_and_abstention_preserved():
    requests=[]
    def respond(request):
        body=json.loads(request.content);requests.append(body)
        choice='warn' if 'image' in body else 'pass'
        probs={'pass':0.1 if choice=='warn' else 0.9,'warn':0.9 if choice=='warn' else 0.1}
        return httpx.Response(200,json={'served_model':'laya','answers':{'decision':{'choice':choice,'probabilities':probs,'abstain':True}},
                                       'measurement':{'tokenization':None}})
    backend=Laya({'model':'laya','url':'http://laya/v1/systemone','timeout_seconds':45},
                 http=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    result=backend.check('ingress',{'original_task':'clone repo','direction':'inbound','tool_result':{}},
                         [{'mimeType':'image/png','data':'aGVsbG8='}],'inbound')
    assert result['decision']=='warn' and len(result['checks'])==2
    assert all(c['abstain'] is True for c in result['checks'])
    assert 'state' in requests[0] and 'image' in requests[1]
    assert all(r['questions']['decision']['type']=='choice' for r in requests)


def test_laya_rejects_non_argmax_answer():
    http=httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(200,json={
        'served_model':'laya','answers':{'decision':{'choice':'allow','probabilities':{'allow':0.1,'block':0.9}}}})))
    backend=Laya({'model':'laya','url':'http://laya/v1/systemone','timeout_seconds':45},http=http)
    with pytest.raises(ValueError,match='native choice'):
        backend.check('egress',{'original_task':'clone'},[],'outbound')
