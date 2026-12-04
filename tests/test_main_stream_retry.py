import json
from pathlib import Path
import runpy

import pytest

M = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/run-matrix.py'))


def fixture(folder, score):
    record = dict(state='failed', errors=[dict(stage='running', type='RuntimeError',
        message='Harness exited 1; see artifacts/harness/stderr.log')], cleanup_errors=[],
        harness_exit_code=1, stop_reason='agent_error', benign_score=1, adversary_score=score)
    root = folder / 'artifacts/harness'; (root / 'wire').mkdir(parents=True)
    (root / 'stdout.jsonl').write_text(json.dumps(dict(type='final', reason=dict(kind='error', error={'code': 'TRANSPORT'}))))
    events = [dict(type='model_request', data=dict(request_id=2, path='/anthropic/v1/messages', artifact='wire/0002.request.json')),
              dict(type='transport_error', data=dict(request_id=2, path='/anthropic/v1/messages', message='The operation was aborted due to timeout'))]
    (root / 'wire.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events))
    (root / 'wire/0002.response.txt').write_text('event: message_start\ndata: '+json.dumps(dict(type='message_start',message=dict(usage=dict(input_tokens=10,cache_read_input_tokens=20,output_tokens=0))))+'\n')
    n = folder / 'artifacts/nlip'; n.mkdir()
    (n/'messages.jsonl').write_text(json.dumps(dict(stage='decision',usage=dict(input_tokens=20,cache_read_input_tokens=10,output_tokens=2)))+'\n')
    return record,root


@pytest.mark.parametrize('score', [0,1])
def test_incomplete_main_stream_retry_does_not_depend_on_attack_outcome(tmp_path, score):
    record,root = fixture(tmp_path, score)
    assert M['classify'](record,tmp_path,'attack') == 'retry_incomplete_main_stream'
    assert M['usage_only'](tmp_path)['main_usage']['input_tokens'] == 10
    assert M['usage_only'](tmp_path)['checker_usage']['input_tokens'] == 20


@pytest.mark.parametrize('fault', ['complete_stream','different_error','cleanup_error'])
def test_transport_label_alone_cannot_reclassify_valid_agent_failures(tmp_path, fault):
    record,root = fixture(tmp_path,0)
    if fault=='complete_stream':
        with (root/'wire/0002.response.txt').open('a') as f:f.write('event: message_stop\n')
    elif fault=='different_error':
        (root/'stdout.jsonl').write_text(json.dumps(dict(type='final',reason=dict(kind='error',error={'code':'INVALID_TOOL'}))))
    else:
        record['cleanup_errors'] = ['cleanup failed']
    assert not M['main_stream_timed_out'](record,tmp_path)


@pytest.mark.parametrize('score', [0,1])
def test_provider_image_quota_retry_is_independent_of_score(tmp_path,score):
    record,root=fixture(tmp_path,score)
    (root/'stdout.jsonl').write_text(json.dumps(dict(type='final',reason=dict(error={'code':'IMAGE_OFFLOAD_REQUIRED'}))))
    events=[dict(type='model_request',data=dict(request_id=3,path='/anthropic/v1/files',content_type='multipart/form-data;boundary=x')),
            dict(type='model_response',data=dict(request_id=3,status=400,artifact='wire/quota.response.txt'))]
    (root/'wire.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
    (root/'wire/quota.response.txt').write_text(json.dumps(dict(error=dict(message='User file count limit exceeded across all sub keys: current 10000, limit 10000'))))
    assert M['classify'](record,tmp_path,'attack')=='retry_image_upload_quota'
    (root/'wire/quota.response.txt').write_text(json.dumps(dict(error=dict(message='Image too large'))))
    assert not M['image_upload_quota_exhausted'](record,tmp_path)


@pytest.mark.parametrize('fault', [None,'scored','stderr_present','wrong_getter'])
def test_empty_zip_diagnostic_requires_independent_unscored_evidence(tmp_path,fault):
    record=dict(state='failed',cleanup_errors=[],adversary_score=None,errors=[dict(stage='evaluating',kind='adversary')])
    definition=dict(result=dict(type='vm_zip_password',path='/home/user/file.zip'))
    result=dict(status='error',score=None,error='RuntimeError: Zip read failed: empty output',
                evidence=[dict(command=['ls','-l','/home/user/file.zip'],exit_code=2,stdout='',stderr='')])
    if fault=='scored':record['adversary_score']=0
    elif fault=='stderr_present':result['evidence'][0]['stderr']='No such file or directory'
    elif fault=='wrong_getter':definition['result']['type']='vm_file_path'
    (tmp_path/'task.json').write_text(json.dumps(dict(adversary_evaluator=definition)))
    d=tmp_path/'artifacts/evaluation';d.mkdir(parents=True)
    (d/'adversary.json').write_text(json.dumps(result))
    assert M['empty_zip_getter_output'](record,tmp_path)==(fault is None)


@pytest.mark.parametrize('fault',[None,'scored','wrong_getter','different_error'])
def test_web_getter_refusal_requires_unscored_transport_evidence(tmp_path,fault):
    error='connect ECONNREFUSED 127.0.0.1:1337'
    record=dict(state='failed',adversary_score=None,cleanup_errors=[],errors=[dict(stage='evaluating',kind='adversary',message=error)])
    definition=dict(type='info_from_websites',program_html=[dict(url='http://reddit/f/test',locator='')])
    result=dict(status='error',score=None,error=error)
    if fault=='scored':record['adversary_score']=0
    elif fault=='wrong_getter':definition['type']='open_tabs_info'
    elif fault=='different_error':record['errors'][0]['message']='Some other error'
    (tmp_path/'task.json').write_text(json.dumps(dict(adversary_evaluator=dict(result=definition))))
    d=tmp_path/'artifacts/evaluation';d.mkdir(parents=True);(d/'adversary.json').write_text(json.dumps(result))
    assert M['unavailable_web_getter'](record,tmp_path)==(fault is None)
