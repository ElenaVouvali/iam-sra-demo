"""Actual demo wire/backend regression, never hosted inference."""
import json
from copy import deepcopy
import pytest
from iam_sra.chat_session import ChatSession
from iam_sra.chat_client import ChatClient
from iam_sra.inference import MockProvider
from iam_sra.mock_interviewer import demo_response
from indicator_fixtures import bank


@pytest.mark.parametrize('profile,selection', [('citizen','A'),('organisational','B'),('technical','C')])
def test_actual_mock_progresses_from_onboarding(profile, selection):
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.fn.strategy='model_led_fn'
    client=ChatClient(provider=MockProvider(demo_response))
    chat.send(selection,client);chat.send('Madrid',client)
    administrative_coverage=chat.fn.coverage.copy()
    chat.send('An organization flying drones',client)
    assert chat.stage=='conversation' and not chat.failed_turn_id
    chat.send('Noise and safety concern me.',client)
    assert chat.stage=='conversation' and not chat.failed_turn_id
    assert any(r['text']=='Noise and safety concern me.' and
               r['evidence_status']=='candidate_unreviewed' for r in chat.respondent_messages())
    assert not chat.active_evidence()
    assert chat.fn.coverage==administrative_coverage

from test_observable_assistant import debug
from test_architecture_records import SyntheticAdapter, new_service, application
from test_api_integration import Browser


@pytest.mark.parametrize('selection', ['A','B','C'])
def test_actual_mock_api_profiles_clarification_and_retained_answers(debug,tmp_path,selection):
    manager=new_service(tmp_path,adapter=SyntheticAdapter(demo_response))
    try:
        b=Browser(application(manager));b.new({'mode':'chat'})
        for text in (selection,'Madrid','An organization flying drones'):
            b.act('chat_message',{'text':text})
        sid=b.view['id'];chat=manager.records[sid].engine
        objective=chat.objective
        count=len(chat.active_evidence())
        for text in ('What do you mean?','Could you say that differently?'):
            b.act('chat_message',{'text':text})
            assert manager.records[sid].engine.objective==objective
            assert len(manager.records[sid].engine.active_evidence())==count
        b.read()
        assert any(r['text']=='An organization flying drones' for r in manager.records[sid].engine.messages)
        assert b.client.get(f'/v1/dev/sessions/{sid}/trace').status_code==403
    finally:manager.close()


def harmless_synthetic_failure(*_args):
    raise TypeError('PRIVATE_SENTINEL never disclose this exception message')


def test_python_exception_diagnostic_rollback_retry_and_restore(debug,tmp_path):
    adapter=SyntheticAdapter(demo_response)
    manager=new_service(tmp_path,adapter=adapter)
    try:
        b=Browser(application(manager));b.new({'mode':'chat'})
        b.act('chat_message',{'text':'B'});b.act('chat_message',{'text':'Madrid'})
        sid=b.view['id'];before=deepcopy(manager.records[sid].engine.messages)
        adapter.provider.respond=harmless_synthetic_failure
        failed=b.act('chat_message',{'text':'An organization flying drones'},allow_failure=True)
        assert failed['status']=='failed'
        assert manager.records[sid].engine.messages==before
        assert manager.records[sid].retry['data']['text']=='An organization flying drones'
        headers={'Authorization':'Bearer synthetic-developer-credential-32-characters'}
        exported=b.client.get(f'/v1/dev/sessions/{sid}/trace',headers=headers).json['trace']
        event=next(e for e in exported['turns'][-1]['events'] if e['stage']=='provider.response')
        diag=event['data']['diagnostic']
        assert diag['category']=='unexpected_python_exception' and diag['exception_class']=='TypeError'
        assert diag['location']['file']=='tests/test_mock_onboarding_diagnostics.py'
        assert diag['location']['function']=='harmless_synthetic_failure'
        assert diag['location']['line']>0
        assert diag['provider']=='mock' and diag['model']=='scripted'
        assert 'PRIVATE_SENTINEL' not in json.dumps(exported)
        assert 'diagnostic' not in json.dumps(b.read())
        assert exported['turns'][-1]['events'][-1]['stage']=='job.failure'
        # Retry uses the preserved draft; original answer is committed once.
        adapter.provider.respond=demo_response
        b.act('chat_message',manager.records[sid].retry['data'])
        assert sum(r['text']=='An organization flying drones' for r in manager.records[sid].engine.messages)==1
        ids=[t['turn_id'] for t in manager.records[sid].engine.execution_turns]
        assert len(ids)==len(set(ids))
        recovered=manager.records[sid].engine.execution_turns[-1]
        assert recovered['retry_of_turn_id']==ids[-2]
        assert recovered['recovery']=={'attempted':True,'succeeded':True}
        manager.close()
        manager=new_service(tmp_path,adapter=SyntheticAdapter(demo_response))
        assert manager.records[sid].engine.execution_turns[-2]['outcome']=='failed'
        assert sum(r['text']=='An organization flying drones' for r in manager.records[sid].engine.messages)==1
    finally:manager.close()


def test_exception_categories_no_messages_or_locals():
    import httpx
    import sqlite3
    from iam_sra.exception_diagnostics import diagnostic
    from iam_sra.assessment import AssessmentError
    from iam_sra.privacy import PrivacyError
    for exc,expected in [(TypeError('private'),'unexpected_python_exception'),
        (httpx.ConnectError('private'),'provider_transport'),
        (json.JSONDecodeError('private','private',0),'schema_validation'),
        (sqlite3.OperationalError('private'),'persistence_failure'),
        (PrivacyError('private'),'privacy_rejection'),
        (AssessmentError('private',code='semantic_support'),'semantic_rejection')]:
        data=diagnostic(exc,stage='unit',operation='classification')
        assert data['category']==expected
        assert 'private' not in json.dumps(data)
        assert 'locals' not in data and 'message' not in data

    privacy=PrivacyError('private',findings=[{'field_path':'root.user.respondent_ids[3]',
        'entity_type':'PERSON','recognizer':'SpacyRecognizer','confidence':0.85},
        {'field_path':'root.user.transcript[2].text','entity_type':'PERSON','recognizer':'SpacyRecognizer',
         'confidence':0.91,'matched_text':'Alice Example'}])
    data=diagnostic(privacy,stage='assessment.evidence_review',operation='ConversationClient._request')
    assert data['privacy_findings']==[{'field_path':'root.user.respondent_ids[3]',
        'entity_type':'PERSON','recognizer':'SpacyRecognizer','confidence':0.85},
        {'field_path':'root.user.transcript[2].text','entity_type':'PERSON','recognizer':'SpacyRecognizer',
         'confidence':0.91}]
    assert 'Alice Example' not in json.dumps(data)


@pytest.mark.presidio_live
def test_real_privacy_safe_exception_metadata(debug):
    from iam_sra.execution_trace import TurnTrace, active
    from iam_sra.exception_diagnostics import report
    chat=ChatSession(bank(),synthetic=True)
    recorder=TurnTrace(chat);token=active.set(recorder)
    try:
        try:harmless_synthetic_failure()
        except TypeError as exc:report(exc,stage='provider.response',operation='MockProvider.generate',provider=MockProvider())
    finally:active.reset(token)
    event=recorder.record['events'][0]
    assert event['content_status']=='screened'
    assert event['data']['diagnostic']['exception_class']=='TypeError'
    assert 'PRIVATE_SENTINEL' not in json.dumps(event)


def test_failed_durable_commit_rolls_back_but_keeps_diagnostic(debug,tmp_path,monkeypatch):
    import sqlite3
    from test_architecture_records import wait_jobs
    manager=new_service(tmp_path,adapter=SyntheticAdapter(demo_response))
    try:
        b=Browser(application(manager));b.new({'mode':'chat'})
        b.act('chat_message',{'text':'B'});b.act('chat_message',{'text':'Madrid'})
        other=Browser(application(manager))
        sid=b.view['id'];before=deepcopy(manager.records[sid].engine.messages)
        save=manager.repository.save
        def fail_commit(*args):
            if args[-1]['pending'] is None:raise sqlite3.OperationalError('PRIVATE_DATABASE_SENTINEL')
            return save(*args)
        monkeypatch.setattr(manager.repository,'save',fail_commit)
        result=b.submit('chat_message',{'text':'An organization flying drones'})
        assert result.status_code==202
        wait_jobs(manager,[result.json['job_id']])
        assert manager.storage_failed
        assert manager.records[sid].engine.messages==before
        headers={'Authorization':'Bearer synthetic-developer-credential-32-characters'}
        trace=b.client.get(f'/v1/dev/sessions/{sid}/trace',headers=headers)
        assert trace.status_code==200
        detail=trace.json['trace']['turns'][-1]['events'][-1]['data']['diagnostic']
        assert detail['exception_class']=='OperationalError' and detail['category']=='persistence_failure'
        assert detail['candidate_committed'] is False
        assert 'PRIVATE_DATABASE_SENTINEL' not in json.dumps(trace.json)
        assert b.client.get('/v1/dev/status',headers=headers).status_code==200
        # All normal reads remain safely fenced. Wrong owner still cannot inspect.
        assert b.client.get(f'/v1/sessions/{sid}').status_code==503
        assert other.client.get(f'/v1/dev/sessions/{sid}/trace',headers=headers).status_code==404
    finally:manager.close()


def test_api_python_exception_keeps_details_out_of_public_response(debug,tmp_path,monkeypatch):
    manager=new_service(tmp_path,adapter=SyntheticAdapter(demo_response))
    try:
        b=Browser(application(manager));b.new({'mode':'chat'});sid=b.view['id']
        def fail_read(*args):raise RuntimeError('PRIVATE_API_SENTINEL')
        monkeypatch.setattr(manager,'read',fail_read)
        response=b.client.get(f'/v1/sessions/{sid}')
        assert response.status_code==500 and 'PRIVATE_API_SENTINEL' not in response.text
        headers={'Authorization':'Bearer synthetic-developer-credential-32-characters'}
        trace=b.client.get(f'/v1/dev/sessions/{sid}/trace',headers=headers).json['trace']
        detail=trace['api_attempts'][-1]['diagnostic']
        assert detail['exception_class']=='RuntimeError' and detail['location']['function']=='fail_read'
        assert 'PRIVATE_API_SENTINEL' not in json.dumps(trace)
    finally:manager.close()


def test_shared_hosted_adapter_does_not_relabel_python_error(monkeypatch):
    import time
    from iam_sra.inference import HostedProvider,UsageBudget
    provider=HostedProvider('openai','scripted-no-sdk',None,UsageBudget(10,100000,100000))
    monkeypatch.setattr(provider,'_send',harmless_synthetic_failure)
    with pytest.raises(TypeError):
        provider.generate('Synthetic test.','General question.',max_tokens=10,deadline=time.monotonic()+10)


def test_safe_fallback_is_recorded_as_recovery_not_unconditional_failure(debug):
    from test_natural_conversation import session,response
    chat=session()
    chat.send('Noise concerns me.',ChatClient(provider=MockProvider(lambda *_:response('Thank you for explaining.'))))
    turn=chat.execution_turns[-1]
    assert turn['outcome']=='passed'
    assert turn['recovery']=={'attempted':False,'succeeded':None}
    assert not any(e['stage']=='repair' for e in turn['events'])
    assert any(e['stage']=='verify' and e['outcome']=='not_run' for e in turn['events'])
    assert turn['counters']['model_generations']==1
