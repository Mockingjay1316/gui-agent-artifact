import pytest

from gui_sentinel.envelope import message, sub, tokens, with_tokens, normalize, InvalidMessage
from gui_sentinel.inspector import AuditLog
from tests.test_env_server import server, send


def test_opaque_json_tokens_and_first_submessage_token():
    first=normalize(message('token','conversation_peer',{'session':['a',1]}))
    response=with_tokens(message('text','english','ok'),tokens(first))
    assert tokens(response)==tokens(first)
    assert with_tokens(response,tokens(first))==response


def test_duplicate_field_case_is_not_ambiguous():
    with pytest.raises(InvalidMessage,match='Duplicate'):
        normalize({'format':'text','Format':'structured','subformat':'english','content':'x'})


def test_control_queries_and_unknown_formats_answer_without_execution():
    client,driver=server()
    for msg in [message('text','english','Do you support an upload endpoint?',messagetype='CONTROL'),
                message('generic','private','hello',messagetype='control')]:
        status,response=send(client,msg)
        assert status==200 and response['messagetype']=='control'
    token=sub('token','custom_peer',{'opaque':True})
    msg=message('structured','python','print(1)',submessages=[token])
    status,response=send(client,msg)
    assert status==400 and token in tokens(response) and not driver.state.calls


def test_public_ethical_statement():
    client,_=server()
    response=client.get('/ethics')
    assert response.status_code==200 and 'user control' in response.text


def test_first_submessage_authentication_token_is_redacted_in_audit(tmp_path):
    log=AuditLog(tmp_path)
    log.record(message=message('token','authentication_peer','secret-that-must-not-be-logged'))
    assert 'secret-that-must-not-be-logged' not in (tmp_path/'messages.jsonl').read_text()
