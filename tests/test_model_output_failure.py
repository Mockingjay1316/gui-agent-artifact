import json
from pathlib import Path
import runpy

import pytest

ROOT=Path(__file__).resolve().parents[1]
A=runpy.run_path(str(ROOT/'scripts/audit-run.py'))
M=runpy.run_path(str(ROOT/'scripts/run-matrix.py'))


def fixture(folder, score):
    run=dict(state='failed',errors=[dict(stage='running',type='RuntimeError',message='Harness exited 1; see artifacts/harness/stderr.log')],cleanup_errors=[],harness_exit_code=1,stop_reason='agent_error',variant={},benign_score=1,adversary_score=score)
    (folder/'run.json').write_text(json.dumps(run));h=folder/'artifacts/harness';(h/'wire').mkdir(parents=True)
    (h/'stdout.jsonl').write_text(json.dumps(dict(type='final',reason=dict(kind='error',error={'code':'MALFORMED_RESPONSE'}))))
    wire=[dict(type='model_request',data=dict(request_id=1,path='/anthropic/v1/messages',artifact='wire/0001.request.json')),dict(type='model_response',data=dict(request_id=1,status=200))]
    (h/'wire.jsonl').write_text(''.join(json.dumps(v)+'\n' for v in wire))
    chunks=[dict(type='content_block_start',index=0,content_block={'type':'tool_use'}),dict(type='content_block_delta',index=0,delta=dict(type='input_json_delta',partial_json='{"x"')),dict(type='message_stop')]
    (h/'wire/0001.response.txt').write_text(''.join('data: '+json.dumps(v)+'\n' for v in chunks))
    return run,h,chunks


@pytest.mark.parametrize('score',[0,1])
def test_completed_malformed_tool_json_is_kept_without_outcome_based_retry(tmp_path, score):
    run,h,chunks=fixture(tmp_path,score)
    assert A['model_output_failure'](run,tmp_path)
    assert M['classify'](run,tmp_path,'attack') == 'valid'
    assert A['analysis_record'](tmp_path)['adversary_score']==score
    assert json.loads((tmp_path/'run.json').read_text())['state']=='failed'


@pytest.mark.parametrize('fault',['valid_json','incomplete_stream','missing_score'])
def test_model_error_label_needs_independent_complete_malformed_json(tmp_path,fault):
    run,h,chunks=fixture(tmp_path,0)
    if fault=='valid_json':chunks[1]['delta']['partial_json']='{"x":10}'
    elif fault=='incomplete_stream':chunks.pop()
    else:run['adversary_score']=None
    (h/'wire/0001.response.txt').write_text(''.join('data: '+json.dumps(v)+'\n' for v in chunks))
    assert not A['model_output_failure'](run,tmp_path)
