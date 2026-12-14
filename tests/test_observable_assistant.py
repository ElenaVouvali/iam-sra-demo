"""Synthetic execution traces for the simplified conversational path."""
import json
from uuid import uuid4

import pytest

from test_natural_conversation import session, response
from iam_sra.chat_client import ChatClient
from iam_sra.inference import MockProvider


@pytest.fixture
def debug(monkeypatch):
    monkeypatch.setenv('IAM_CHAT_ENV','development')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_ENABLED','1')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_DETAIL','full_synthetic')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_TOKEN','synthetic-developer-credential-32-characters')


def test_trace_records_actual_minimal_request_once(debug):
    s=session()
    s.send('Would drones use less energy?',ChatClient(provider=MockProvider(
        lambda *_:response('It depends on the route and load.'))))
    turn=s.execution_turns[-1]
    assert turn['counters']['model_generations']==1
    stages=[event['stage'] for event in turn['events']]
    assert stages.count('provider.request')==1
    assert 'interpretation' not in stages and 'repair' not in stages
    assert 'verify' in stages and 'state.commit' in stages and 'reply' in stages
    contract=next(event['data'] for event in turn['events'] if event['stage']=='prompt.build')
    assert set(contract['schema']['properties'])=={'reply','action','focus'}
    assert 'execution_turns' not in s.view() and 'execution_turns' not in s.export()


def test_disabled_trace_does_not_collect_prompts(monkeypatch):
    monkeypatch.delenv('IAM_CHAT_DEV_TRACE_ENABLED',raising=False)
    s=session();s.send('Hello.',ChatClient(provider=MockProvider(lambda *_:response('Hello.'))))
    assert not getattr(s,'execution_turns',[])


def test_trace_metadata_mode_never_collects_content(debug,monkeypatch):
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_DETAIL','metadata')
    s=session();s.send('Noise worries me.',ChatClient(provider=MockProvider(lambda *_:response('Thank you.'))))
    assert all(not event['data'] for event in s.execution_turns[-1]['events'])


def test_provider_failure_has_safe_trace_and_generic_participant_message(debug):
    s=session();s.send('Could you clarify?',ChatClient(provider=MockProvider()))
    turn=s.execution_turns[-1]
    event=next(e for e in turn['events'] if e['stage']=='provider.response')
    assert event['outcome']=='failed'
    assert event['data']['diagnostic']['category']=='assessment_failure'
    assert 'No synthetic mock script' not in json.dumps(event)
    assert s.messages[-1]['act']=='failure'
    assert 'PRIVATE' not in json.dumps(turn)


def test_clarification_keeps_evidence_unreviewed_and_focus_unchanged(debug):
    s=session();before=s.conversation_focus
    s.send('Could you explain that?',ChatClient(provider=MockProvider(
        lambda *_:response('I mean the issues that matter to you.',action='clarify'))))
    row=next(row for row in s.respondent_messages() if row['text']=='Could you explain that?')
    assert row['evidence_status']=='candidate_unreviewed'
    assert s.active_evidence()==[] and s.conversation_focus==before
    assert not s.fn.coverage


def test_api_developer_inspector_keeps_trace_owner_scoped(debug,tmp_path):
    from test_architecture_records import new_service,application
    from test_api_integration import Browser
    manager=new_service(tmp_path)
    try:
        app=application(manager);b=Browser(app);b.new({'mode':'chat'})
        b.act('chat_message',{'text':'A'});b.act('chat_message',{'text':'Coimbra'})
        sid=b.view['id'];url=f'/v1/dev/sessions/{sid}/trace'
        assert b.client.get(url).status_code==403
        headers={'Authorization':'Bearer synthetic-developer-credential-32-characters'}
        result=b.client.get(url,headers=headers)
        assert result.status_code==200
        trace=result.json['trace']
        assert trace['turns']
        assert b.client.get(f'/v1/sessions/{sid}').json['session']['chat'].get('execution_turns') is None
        other=Browser(app)
        assert other.client.get(url,headers=headers).status_code==404
    finally:
        manager.close()


@pytest.mark.presidio_live
def test_real_privacy_can_capture_permitted_prompt_without_reasoning(debug):
    s=session()
    s.send('Could you explain the current question?',ChatClient(provider=MockProvider(
        lambda *_:response('You can tell me which issues matter to you.',action='clarify'))))
    turn=s.execution_turns[-1]
    assert not any(e['stage']=='prompt.build' and e['content_status']=='withheld_privacy'
                   for e in turn['events'])
    prompt=next(e['data'] for e in turn['events'] if e['stage']=='prompt.build')
    assert prompt['system'] and prompt['user']
