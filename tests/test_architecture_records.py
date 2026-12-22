from natural_fixture import natural_wire
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Event, Lock
import time
from uuid import uuid4

import pytest

from iam_sra.aggregation import aggregate_indicator_results
from iam_sra.api import create_app
from iam_sra.api.adapter import ControllerAdapter
from iam_sra.api.service import AssessmentService
from iam_sra.api.session_repository import SessionRepository, encode as encode_session, restore as restore_session, owner_key
from iam_sra.assessment import AssessmentError
from iam_sra.chat_session import ChatSession
from iam_sra.fn_indicator_report import validate_batch
from iam_sra.inference import MockProvider
from iam_sra.research_record import research_record
from iam_sra.settings import config
from indicator_fixtures import bank
from test_api_integration import Browser


class SyntheticAdapter(ControllerAdapter):
    def __init__(self, respond=None):
        def wire(_system, payload, _schema):
            request = json.loads(payload)
            if 'indicators' in request:
                return {'decisions': [{'indicator_id': item['indicator_id'], 'applicability': 'undetermined',
                                       'evidence': [], 'reason': 'No scoped basis in this synthetic fixture.', 'match': None}
                                      for item in request['indicators']]}
            if 'conversation' in request:
                return {'reply':'Thank you. What would you like me to understand about that?',
                        'action':'continue','focus':None}
            if 'respondent_ids' in request:
                transcript=request['transcript']
                rows=[]
                for evidence_id in request['respondent_ids']:
                    source=next(row for row in transcript if row['id']==evidence_id)
                    interaction=source['text']=='I am a citizen' or source['text']=='Coimbra'
                    rows.append({'evidence_id':evidence_id,
                        'disposition':'interaction_only' if interaction else 'testimony',
                        'modes':[] if interaction else ['uncertain'] if 'not sure' in source['text'].lower() else ['reported']})
                return {'messages':rows,'scope':[]}
            return {'reply':'Thank you.','action':'continue','focus':None}
        super().__init__(engine_factory=lambda: None, readiness=lambda: {'privacy': 'synthetic', 'corpus': 'synthetic'},
                         provider=MockProvider(respond or wire))

    def create_chat(self, depth='short', assisted=False, session_id=None):
        chat = ChatSession(bank(), depth, True, assisted, session_id=session_id)
        chat.architecture_v2 = True
        chat.fn.strategy = 'model_led_fn'
        chat.inference_configuration['fn_interview_strategy'] = chat.fn.strategy
        chat.model_provenance = {'provider': 'mock', 'model': 'scripted'}
        return chat



def application(service):
    return create_app({'TESTING': True, 'SECRET_KEY': 'test-only-fn-stable-browser-signing-secret'}, service=service)


def new_service(tmp_path, adapter=None, **options):
    return AssessmentService(adapter or SyntheticAdapter(), repository=SessionRepository(tmp_path/'interviews.sqlite'),
                             capacity=64, workers=8, queue_size=64, **options)


def wait_jobs(manager, jobs):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with manager.lock:
            if all(manager.jobs[j].status in {'completed', 'failed'} for j in jobs):
                return
        time.sleep(.01)
    raise AssertionError('Jobs did not finish in the fixture deadline.')


@pytest.mark.parametrize('count', [1, 5, 10, 50])
def test_load_isolated_ordered_durable_browsers(tmp_path, count):
    overlap = Lock()
    running, peak = 0, 0
    def answer(system, payload, schema):
        nonlocal running, peak
        request = json.loads(payload)
        with overlap:
            running += 1
            peak = max(peak, running)
        try:
            time.sleep(.12)
            return {'reply':'Before today, had you heard about healthcare drone deliveries?',
                    'action':'continue','focus':None}
        finally:
            with overlap:
                running -= 1
    adapter = SyntheticAdapter(answer)
    service = new_service(tmp_path, adapter)
    try:
        app = application(service)
        browsers = [Browser(app) for _ in range(count)]
        for b in browsers:
            b.new({'mode': 'chat'})
            b.act('chat_message', {'text': 'I am a citizen.'})
            b.act('chat_message', {'text': 'Coimbra'})
        expected = {}
        def submit(item):
            n, browser = item
            key = str(uuid4())
            message = 'Yes. I know a drone is an aircraft without a pilot inside. My example number is ' + str(n) + '.'
            response = browser.submit('chat_message', {'text': message}, request_id=key)
            assert response.status_code == 202, response.json
            return browser.view['id'], (message, key, browser.view['version']), response.json['job_id']
        with ThreadPoolExecutor(max_workers=min(20,count)) as pool:
            submitted = list(pool.map(submit, enumerate(browsers)))
        expected = {sid: value for sid, value, _ in submitted}
        jobs = [job for _, _, job in submitted]
        wait_jobs(service, jobs)
        cookie_values = [b.client.get_cookie('iam_sra_owner').value for b in browsers]
        assert all(service.jobs[j].status == 'completed' for j in jobs)
        assert 1 <= peak <= 8
        if count > 4:
            assert peak > 1
        for b in browsers:
            own = b.read()
            assert [m['text'] for m in own['chat']['messages'] if m['role'] == 'respondent'] == [
                'I am a citizen.', 'Coimbra', expected[own['id']][0]]
        if count > 1:
            denied = browsers[0].client.get('/v1/sessions/' + browsers[1].view['id'])
            assert denied.status_code == 404
    finally:
        service.close()
    restored = new_service(tmp_path, adapter)
    try:
        app = application(restored)
        for sid, cookie in zip(expected, cookie_values):
            client = app.test_client()
            client.set_cookie('iam_sra_owner', cookie)
            refreshed = client.get('/v1/sessions/'+sid)
            assert refreshed.status_code == 200
            assert expected[sid][0] in [m['text'] for m in refreshed.json['session']['chat']['messages']]
            assert restored.records[sid].engine._screening_receipts
        client = app.test_client()
        client.set_cookie('iam_sra_owner', cookie_values[0])
        sid = next(iter(expected))
        answer_text, key, version = expected[sid]
        csrf = client.get('/v1/capabilities').json['csrf_token']
        duplicate = client.post('/v1/sessions/'+sid+'/actions', headers={'X-CSRF-Token': csrf},
            json={'action': 'chat_message', 'data': {'text': answer_text}, 'expected_version': version,
                  'request_id': key})
        assert duplicate.status_code == 200 and duplicate.json['duplicate']
    finally:
        restored.close()


def test_interrupted_job_recovers_screened_draft_and_rejects_late_commit(tmp_path):
    started = Event()
    release = Event()
    adapter = SyntheticAdapter()
    apply = adapter.apply
    def blocked(engine, action, data, deadline):
        if data.get('text') == 'Coimbra':
            started.set()
            assert release.wait(5)
        return apply(engine, action, data, deadline)
    adapter.apply = blocked
    service = new_service(tmp_path, adapter)
    try:
        created = service.create('owner', 'chat')
        sid = created['id']
        def send(text):
            current = service.read(sid, 'owner')
            return service.submit(sid, 'owner', {'action': 'chat_message', 'data': {'text': text},
                'expected_version': current['version'], 'request_id': str(uuid4())})[1]['job_id']
        wait_jobs(service, [send('A')])
        send('Coimbra')
        assert started.wait(5)
    finally:
        service.close()
        release.set()
    resumed = new_service(tmp_path, adapter)
    try:
        current = resumed.read(sid, 'owner')
        assert current['busy_job'] is None
        assert current['retry_draft']['data']['text'] == 'Coimbra'
        assert 'Coimbra' not in [m['text'] for m in current['chat']['messages']]
        _, retry = resumed.submit(sid, 'owner', {'action': 'chat_message', 'data': {'text': 'Coimbra'},
            'expected_version': current['version'], 'request_id': str(uuid4())})
        wait_jobs(resumed, [retry['job_id']])
        assert sum(m['text'] == 'Coimbra' for m in resumed.read(sid, 'owner')['chat']['messages']) == 1
    finally:
        resumed.close()


def test_participant_retries_unavailable_assessment_after_service_restart(tmp_path):
    from iam_sra.api.errors import APIError

    class RetryFailAdapter(SyntheticAdapter):
        def __init__(self):
            super().__init__()
            self.retry_calls=0
        def apply(self, engine, action, data, deadline):
            if action=='chat_assessment_retry':
                self.retry_calls+=1
                raise APIError('model_failure',503)
            return super().apply(engine,action,data,deadline)

    adapter=RetryFailAdapter();service=new_service(tmp_path,adapter)
    try:
        initial=service.create('eva-owner-test','chat');sid=initial['id']
        record=service.records[sid];chat=record.engine
        chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
        chat.suggestion={'status':'unavailable','scoring_outcome':'assessment_unavailable_model_failure','revision':chat.revision}
        chat.assessment_evidence_review={'status':'unavailable'}
        record.version+=1
        record.view=service.adapter.present(chat,sid,record.version)
        service._persist(record)

        def request_retry(manager,text):
            current=manager.read(sid,'eva-owner-test')
            return manager.submit(sid,'eva-owner-test',{'action':'chat_message','data':{'text':text},
                'expected_version':current['version'],'request_id':str(uuid4())})[1]['job_id']

        first=request_retry(service,'Please retry the assessment.')
        wait_jobs(service,[first])
        after=service.read(sid,'eva-owner-test')
        assert service.jobs[first].status=='failed'
        assert after['retry_draft']['action']=='chat_assessment_retry'
        operational=[m for m in service.records[sid].engine.messages if m.get('act')=='assessment_retry_request']
        assert len(operational)==1 and operational[0]['evidence_status']=='interaction_only'
    finally:
        service.close()

    resumed=new_service(tmp_path,adapter)
    try:
        after=resumed.read(sid,'eva-owner-test')
        assert after['chat']['suggestion']['status']=='unavailable'
        second=request_retry(resumed,'retry')
        wait_jobs(resumed,[second])
        assert adapter.retry_calls==2
        chat=resumed.records[sid].engine
        operational=[m for m in chat.messages if m.get('act')=='assessment_retry_request']
        assert len(operational)==2
        assert all(m['evidence_status']=='interaction_only' for m in operational)
        assert not any(m['text'] in {'Please retry the assessment.','retry'} and m.get('evidence_status')=='respondent_provided'
                       for m in chat.messages if m['role']=='respondent')
    finally:
        resumed.close()


def test_final_answer_is_durable_before_assessment_failure_and_restores_pending(tmp_path):
    from iam_sra.api.errors import APIError

    def finish_wire(_system,payload,_schema):
        request=json.loads(payload)
        latest=next((row['content'] for row in reversed(request.get('conversation', [])) if row['role']=='user'), '')
        if latest == 'A':
            return {'reply':'Thank you. I will use the Citizen perspective.', 'action':'continue', 'focus':None,
                    'context_update':{'perspective':'citizen','perspective_quote':'A','perspective_explicit':True}}
        if latest == 'Coimbra':
            return {'reply':'Thank you. I will keep Coimbra as unverified context.', 'action':'continue', 'focus':None,
                    'context_update':{'city':'Coimbra','city_quote':'Coimbra'}}
        if latest:
            return {'reply':'Thank you for sharing that. I will prepare the assessment now.',
                    'action':'finish','focus':None}
        return {'reply':'Thank you.','action':'continue','focus':None}

    class AssessmentFailureAdapter(SyntheticAdapter):
        def __init__(self):
            super().__init__(respond=finish_wire)
        def apply(self,engine,action,data,deadline):
            if action=='chat_assessment_retry':raise APIError('model_failure',503)
            return super().apply(engine,action,data,deadline)

    adapter=AssessmentFailureAdapter();service=new_service(tmp_path,adapter)
    owner='participant-owner-test'
    try:
        sid=service.create(owner,'chat')['id']
        def submit(text):
            current=service.read(sid,owner)
            return service.submit(sid,owner,{'action':'chat_message','data':{'text':text},
                'expected_version':current['version'],'request_id':str(uuid4())})[1]['job_id']
        wait_jobs(service,[submit('A')]);wait_jobs(service,[submit('Coimbra')])
        final='I would want clear evidence about the effect on residents.'
        job=submit(final);wait_jobs(service,[job])
        assert service.jobs[job].status=='failed'
        saved=service.read(sid,owner)
        chat=service.records[sid].engine
        assert chat.stage=='assessment_pending'
        assert sum(row['text']==final for row in chat.respondent_messages())==1
        assert saved['chat']['completion']['assessment_status']=='pending'
        assert saved['retry_draft']['action']=='chat_assessment_retry'
    finally:
        service.close()

    restored=new_service(tmp_path,adapter)
    try:
        restored_chat=restored.records[sid].engine
        assert restored_chat.stage=='assessment_pending'
        assert sum(row['text']==final for row in restored_chat.respondent_messages())==1
        assert restored.read(sid,owner)['chat']['completion']['assessment_status']=='pending'
        with pytest.raises(APIError):restored.read(sid,'another-owner')
    finally:
        restored.close()


def test_partial_assessment_mutation_cannot_change_checkpoint_and_retry_restores(tmp_path):
    from iam_sra.api.errors import APIError
    from iam_sra.inference import cancellation
    from iam_sra.api.session_kind import chat_session

    base=SyntheticAdapter()
    def responder(system,payload,schema):
        request=json.loads(payload)
        latest=next((row['content'] for row in reversed(request.get('conversation', [])) if row['role']=='user'), '')
        if latest == 'A':
            return {'reply':'Thank you. I will use the Citizen perspective.', 'action':'continue', 'focus':None,
                    'context_update':{'perspective':'citizen','perspective_quote':'A','perspective_explicit':True}}
        if latest == 'Coimbra':
            return {'reply':'Thank you. I will keep Coimbra as unverified context.', 'action':'continue', 'focus':None,
                    'context_update':{'city':'Coimbra','city_quote':'Coimbra'}}
        if latest:
            return {'reply':'Thank you. I will prepare the provisional assessment now.',
                    'action':'finish','focus':None}
        return base.provider.respond(system,payload,schema)

    class MutatingAssessmentAdapter(SyntheticAdapter):
        def __init__(self):
            super().__init__(respond=responder)
            self.fail_after_mutation=True
            self.cancellation_was_bound=False
        def apply(self,engine,action,data,deadline):
            if action=='chat_assessment_retry':
                self.cancellation_was_bound=self.cancellation_was_bound or cancellation.get() is not None
                if self.fail_after_mutation:
                    chat=chat_session(engine)
                    chat.suggestion={'status':'suggested','level':9,'explanation':'uncommitted partial mutation'}
                    chat.assessment_evidence_review={'status':'partial_mutation'}
                    chat.messages.append({'id':'partial-assessment','role':'assistant','text':'uncommitted partial result','act':'result_review'})
                    raise APIError('model_failure',503)
            return super().apply(engine,action,data,deadline)

    adapter=MutatingAssessmentAdapter();service=new_service(tmp_path,adapter);owner='checkpoint-owner'
    try:
        sid=service.create(owner,'chat')['id']
        def submit(text):
            current=service.read(sid,owner)
            return service.submit(sid,owner,{'action':'chat_message','data':{'text':text},
                'expected_version':current['version'],'request_id':str(uuid4())})[1]['job_id']
        wait_jobs(service,[submit('A')]);wait_jobs(service,[submit('Coimbra')])
        final='I would consider the effect on residents.'
        first=submit(final);wait_jobs(service,[first])
        assert service.jobs[first].status=='failed'
        checkpoint=service.records[sid].engine
        assert checkpoint.stage=='assessment_pending'
        assert checkpoint.suggestion is None
        assert checkpoint.assessment_evidence_review is None
        assert not any(row.get('id')=='partial-assessment' for row in checkpoint.messages)
        assert sum(row['text']==final for row in checkpoint.respondent_messages())==1
        assert adapter.cancellation_was_bound
    finally:
        service.close()

    adapter.fail_after_mutation=False
    restored=new_service(tmp_path,adapter)
    try:
        saved=restored.read(sid,owner)
        assert saved['chat']['stage']=='assessment_pending'
        assert saved['retry_draft']['action']=='chat_assessment_retry'
        assert sum(row['text']==final for row in restored.records[sid].engine.respondent_messages())==1
        current=saved
        retry=restored.submit(sid,owner,{'action':'chat_message','data':{'text':'retry assessment'},
            'expected_version':current['version'],'request_id':str(uuid4())})[1]['job_id']
        wait_jobs(restored,[retry])
        assert restored.jobs[retry].status=='completed'
        chat=restored.records[sid].engine
        assert chat.stage in {'review','review_addition','assessment_pending'}
        assert chat.assessment_evidence_review is None or chat.assessment_evidence_review.get('status')!='partial_mutation'
        assert chat.suggestion is None or chat.suggestion.get('level')!=9
        assert not any(row.get('id')=='partial-assessment' for row in chat.messages)
        assert sum(row['text']==final for row in chat.respondent_messages())==1
        assert adapter.cancellation_was_bound
    finally:
        restored.close()


def test_chat_refresh_jsonl_export_and_ttl_expiry_are_owner_scoped(tmp_path):
    now=[100.0]
    service=new_service(tmp_path,session_ttl=10,session_max_age=30,clock=lambda:now[0])
    try:
        app=application(service)
        browser=Browser(app)
        sid=browser.new({'mode':'chat'})['id']
        browser.act('chat_message',{'text':'I am answering as a citizen.'})
        refreshed=browser.client.get('/v1/sessions/'+sid)
        assert refreshed.status_code==200
        assert any(row['text']=='I am answering as a citizen.'
                   for row in refreshed.json['session']['chat']['messages'])
        exported=browser.client.get('/v1/sessions/'+sid+'/export?format=jsonl')
        assert exported.status_code==200
        assert exported.mimetype=='application/x-ndjson'
        assert b'participant_conversation' in exported.data

        # Expiration remains the configured boundary; browser reads and saves
        # do not silently extend retention after the session has expired.
        now[0]+=11
        assert browser.client.get('/v1/sessions/'+sid).status_code==410
        assert browser.client.get('/v1/sessions/'+sid+'/export?format=jsonl').status_code==410
    finally:
        service.close()


def test_question_feedback_is_synchronous_private_versioned_and_restart_persistent(tmp_path):
    service=new_service(tmp_path)
    app=application(service)
    browser=Browser(app)
    created=browser.new({'mode':'chat'})
    sid=created['id']
    other_browser=Browser(app)
    other_sid=other_browser.new({'mode':'chat'})['id']
    assert browser.client.get(f'/v1/sessions/{other_sid}').status_code==404
    record=service.records[sid]
    chat=record.engine
    question=next(row for row in chat.messages if row.get('question_feedback_eligible'))
    before_calls=chat.calls
    before_revision=chat.revision
    before_evidence=deepcopy(chat.active_evidence())
    before_jobs=set(service.jobs)
    number=question['question_feedback_number']
    # Message IDs are resolved only inside the owned session URL. A foreign
    # session's unused ID cannot be injected into this session's feedback map.
    other_question=next(row for row in service.records[other_sid].engine.messages
                        if row.get('question_feedback_eligible'))
    response=browser.submit('chat_question_feedback',{'question_id':'m999999',
        'text':'This must not attach to another session.'})
    assert response.status_code==409
    assert other_question['id'] not in service.records[other_sid].engine.question_feedback
    sensitive=browser.submit('chat_question_feedback',{'question_id':question['id'],
        'text':'Please email sample@example.org about this question.'})
    assert sensitive.status_code==200
    preview=browser.read()['preview']
    assert preview['action']=='chat_question_feedback'
    assert 'sample@example.org' not in json.dumps(browser.read())
    assert question['id'] not in chat.question_feedback
    assert chat.calls==before_calls and chat.revision==before_revision
    browser.act('discard_preview')
    response=browser.submit('chat_question_feedback',{'question_id':question['id'],
        'question_number':number,'text':'Please clarify the purpose of this question.'})
    assert response.status_code==200,response.json
    assert set(service.jobs)==before_jobs
    assert chat.calls==before_calls and chat.revision==before_revision
    assert chat.active_evidence()==before_evidence
    saved=browser.read()['chat']['question_feedback'][question['id']]
    assert saved['question_number']==number
    assert saved['text']=='Please clarify the purpose of this question.'
    assert saved['evidence'] is False and saved['readiness_evidence'] is False
    exported=browser.client.get(f'/v1/sessions/{sid}/export?format=jsonl')
    assert exported.status_code==200
    record_json=json.loads(exported.data.decode().splitlines()[0])
    exported_feedback=record_json['conversation']['question_feedback'][question['id']]
    assert exported_feedback['text']==saved['text']
    assert any(row['id']==question['id'] for row in record_json['conversation']['messages'])
    research=research_record(chat)
    assert research['question_feedback'][question['id']]['text']==saved['text']
    assert research['question_feedback'][question['id']]['training_eligible'] is False

    # Clearing a comment is an explicit update and still uses the same ID.
    response=browser.submit('chat_question_feedback',{'question_id':question['id'],'text':''})
    assert response.status_code==200
    assert question['id'] not in browser.read()['chat']['question_feedback']

    # Re-add, restart the service over the disposable SQLite file, and verify
    # owner-scoped state survives without writing a second transcript store.
    browser.act('chat_question_feedback',{'question_id':question['id'],'question_number':number,
        'text':'Persisted comment.'})
    cookie=browser.client.get_cookie('iam_sra_owner').value
    service.close()
    restored=new_service(tmp_path,adapter=service.adapter)
    try:
        resumed=application(restored).test_client()
        resumed.set_cookie('iam_sra_owner',cookie)
        state=resumed.get(f'/v1/sessions/{sid}')
        assert state.status_code==200
        assert state.json['session']['chat']['question_feedback'][question['id']]['text']=='Persisted comment.'
        assert resumed.get(f'/v1/sessions/{other_sid}').status_code==404
    finally:
        restored.close()


def test_legacy_natural_turn_questions_are_reviewable_and_exported_by_message_id(tmp_path):
    service=new_service(tmp_path)
    try:
        browser=Browser(application(service))
        sid=browser.new({'mode':'chat'})['id']
        chat=service.records[sid].engine
        # Mirrors the affected live interview: old snapshots explicitly marked
        # natural replies false, including question-shaped and instruction-
        # shaped prompts. A completion reply remains a non-question target.
        rows=[
            ('m2','perspective','Which perspective would you like to discuss?'),
            ('m5','question','What city should I use as the context?'),
            ('m8','question','What organisation do you work for?'),
            ('m10','natural_reply','Please describe your organisation’s responsibilities.'),
            ('m12','natural_reply','Could you explain how those responsibilities are assigned?'),
            ('m14','natural_reply','Which concerns should we explore first?'),
            ('m16','natural_reply','Please give an example of how this is handled.'),
            ('m18','natural_reply','How are resources currently allocated?'),
            ('m20','natural_reply','Would you describe the plan as approved or still developing?'),
            ('m22','natural_reply','Please tell me what remains to be tested.'),
            ('m24','natural_reply','Who will review the demonstration results?'),
            ('m26','natural_reply','What would need to happen before implementation?'),
            ('m28','natural_reply','Thank you for sharing that. We have finished the conversation.'),
            ('m29','summary','Your answers are ready for review. Say “no changes” to continue.'),
            ('m31','self_assessment_scale','Your self-assessment'),
            ('m35','question','What else would you like to add?'),
        ]
        chat.messages=[{'id':mid,'role':'assistant','act':act,'text':text,
                        'question_feedback_eligible':False}
                       for mid,act,text in rows]
        # A comment already saved on an affected old question stays bound to it.
        chat.question_feedback={'m12':{'question_number':4,'text':'Keep this existing comment.',
            'provided':True,'evidence':False,'readiness_evidence':False,'training_eligible':False}}
        # Round-trip through the same snapshot codec used by SQLite restore.
        from iam_sra.api.session_repository import encode,restore
        body=encode(chat,generation=0,receipts=[],pending=None,preview=None,retry=None)
        chat=restore(service.adapter.create_chat(chat.depth,chat.assisted,sid),body)
        service.records[sid].engine=chat
        service.records[sid].view=service.adapter.present(chat,sid,service.records[sid].version)
        expected=['m2','m5','m8','m10','m12','m14','m16','m18','m20','m22','m24','m26','m29','m31','m35']
        view=browser.read()['chat']
        assert [m['id'] for m in view['messages'] if m.get('question_feedback_eligible')]==expected
        assert view['messages'][12]['question_feedback_eligible'] is False
        assert view['messages'][13]['question_feedback_number']==13
        assert view['messages'][14]['question_feedback_number']==14
        assert view['question_feedback']['m12']['text']=='Keep this existing comment.'
        assert view['question_feedback']['m12']['question_number']==5
        generated=chat._assistant('Please describe one example of that responsibility.',act='natural_reply')
        assert generated['question_feedback_eligible'] is True
        assert generated['question_feedback_number']==16
        before_calls=chat.calls
        before_revision=chat.revision
        completion=browser.submit('chat_question_feedback',{'question_id':'m28','text':'Not a question.'})
        assert completion.status_code==409
        response=browser.submit('chat_question_feedback',{'question_id':'m10','text':'This prompt is clear.'})
        assert response.status_code==200,response.json
        assert chat.calls==before_calls and chat.revision==before_revision
        assert chat.question_feedback['m10']['question_number']==4
        exported=browser.client.get(f'/v1/sessions/{sid}/export?format=jsonl')
        payload=json.loads(exported.data.decode().splitlines()[0])['conversation']
        assert payload['question_feedback']['m10']['text']=='This prompt is clear.'
        assert payload['question_feedback']['m10']['question_number']==4
        assert payload['question_feedback']['m12']['text']=='Keep this existing comment.'
        assert next(row for row in payload['messages'] if row['id']=='m10')['question_feedback_eligible'] is True
        assert next(row for row in payload['messages'] if row['id']=='m28')['question_feedback_eligible'] is False
    finally:
        service.close()


def test_research_export_authorisation_and_deletion(tmp_path, monkeypatch):
    token = 'external-research-token-for-the-test-only'
    monkeypatch.setenv('IAM_SRA_RESEARCH_EXPORT_TOKEN', token)
    service = new_service(tmp_path)
    try:
        browser = Browser(application(service))
        sid = browser.new({'mode': 'chat'})['id']
        browser.act('chat_message', {'text': 'A'})
        browser.act('chat_message', {'text': 'Coimbra'})
        url = f'/v1/research/sessions/{sid}/export'
        assert browser.client.get(url).status_code == 404
        research = browser.client.get(url, headers={'Authorization': 'Bearer '+token})
        assert research.status_code == 200, research.json
        assert len(research.json['indicator_assessments']) == 15
        assert all(r['level'] is None for r in research.json['indicator_assessments'])
        user_export = browser.client.get(f'/v1/sessions/{sid}/export')
        assert b'indicator_assessments' not in user_export.data
        browser.act('chat_message', {'text': 'withdraw'})
        assert browser.client.get(url, headers={'Authorization': 'Bearer '+token}).status_code == 404
        assert browser.client.get(f'/v1/sessions/{sid}/export').status_code == 404
        assert service.repository.load(3600, 3600) == []
    finally:
        service.close()


def test_indicator_batch_requires_exact_active_evidence_and_all_nine_statements():
    fixture = bank()
    scale = [r for r in fixture['statements'] if r['indicator_id'] == 'indicator-01' and r['profile'] == 'citizen']
    scope = {'response_profile': 'citizen'}
    cite = {'evidence_id': 'm4', 'quote': 'I explained the effect and gave a reason.'}
    evidence = [{'evidence_id': 'm4', 'answer': cite['quote'], 'scope': scope,
                 'active': True, 'evidence_status': 'respondent_provided'}]
    match = {'assessments': [
        {'statement_id': r['id'], 'status': 'supported' if r['level'] == 3 else 'insufficient',
         'evidence': [cite] if r['level'] == 3 else []} for r in scale],
        'selected_statement_id': scale[2]['id'], 'alternative_statement_id': scale[3]['id'],
        'explanation': 'The respondent describes reasoning.', 'alternative_distinction': 'No discussion was reported.',
        'material_conflict': False, 'selection_unclear': False, 'gap': ''}
    wire = {'decisions': [{'indicator_id': 'indicator-01', 'applicability': 'applicable', 'evidence': [cite],
                           'match': match, 'reason': 'The question concerned this indicator.'}]}
    assert validate_batch(wire, {'indicator-01': scale}, evidence, scope)['indicator-01']['level'] == 3
    with pytest.raises(AssessmentError):
        validate_batch(wire, {'indicator-01': scale}, [{**evidence[0], 'active': False}], scope)
    wire['decisions'][0]['evidence'] = [{'evidence_id':'m9','quote':'Invented.'}]
    with pytest.raises(AssessmentError):
        validate_batch(wire, {'indicator-01': scale}, evidence, scope)


def test_aggregation_requires_review_and_explicit_scope_alignment():
    profile_keys = {'citizen': ('CRL', (), 5), 'organisational': ('ORL', ('Health unit','Planning'), 4),
                    'technical': ('TRL', ('Container', 'v1', 'Clinic route'), 7)}
    cohort = ('Coimbra', 'healthcare', 'round-1', 'score-1', 'v4', 'a'*64, 'indicator-1', 'indicator-01')
    samples = []
    for profile, (code, parts, level) in profile_keys.items():
        fields = {'citizen': (), 'organisational': ('organisation_or_unit', 'responsibilities'),
                  'technical': ('technical_object', 'object_version', 'intended_environment')}[profile]
        samples.append({'classification': 'synthetic', 'profile': profile, 'assessment_revision': 2,
            'scoring_policy_version': 'score-1', 'assessment_scope': {'city':'Coimbra', 'use_case':'healthcare', **dict(zip(fields,parts))},
            'aggregation_eligibility': {'eligible': True, 'assessment_round':'round-1', 'respondent_key':code, 'reviewed_revision':2},
            'indicator_assessments': [{'profile':profile,'indicator_id':'indicator-01', 'policy_version':'indicator-1',
                'status':'reviewed_accepted', 'aggregation_eligible':True, 'level':level, 'bank_version':'v4',
                'source':{'sha256':'a'*64}}]})
    policy = config('iam_sraa_scoring_policy_v1')['aggregation']
    assert aggregate_indicator_results(samples, policy)['status'] == 'disabled'
    policy.update(mode='synthetic_evaluation', scale_alignment='synthetic_same_threshold',
                  scope_links=[{'id':'case', 'cohort':cohort, 'scopes':{v[0]:v[1] for v in profile_keys.values()}}])
    assert aggregate_indicator_results(samples[:-1], policy)['cross_profile'] == []
    assert aggregate_indicator_results(samples, policy)['cross_profile'][0]['draft_weakest_link'] == 4
    invalid = deepcopy(samples)
    invalid[1]['indicator_assessments'][0].update(status='insufficient_evidence', level=None)
    out = aggregate_indicator_results(invalid, policy)
    assert not out['cross_profile'] and any(row['counts']['unassessed'] == 1 for row in out['groups'])
    assert aggregate_indicator_results(samples + [samples[0]], policy)['cross_profile'] == []


def test_research_schema_meta_match_is_exact_and_structural(monkeypatch):
    from iam_sra.privacy import Finding, PrivacyError, require_safe_data
    class Recognizer:
        def analyze(self, *, text, **kwargs):
            return [Finding('PERSON', 0, len(text))]
    monkeypatch.setattr('iam_sra.privacy.detector', lambda: Recognizer())
    require_safe_data({'schema_version': 'iam-sraa-research-1.0.0',
                       'scoring_policy_version': 'iam-sraa-scoring-1.0.0'})
    with pytest.raises(PrivacyError):
        require_safe_data({'schema_version': 'other person text'})
    with pytest.raises(PrivacyError):
        require_safe_data({'text': 'iam-sraa-research-1.0.0'})
    with pytest.raises(PrivacyError):
        require_safe_data({'scoring_policy_version': 'other person text'})
    with pytest.raises(PrivacyError):
        require_safe_data({'text': 'iam-sraa-scoring-1.0.0'})
    require_safe_data({'conversation': [{'id': 'm17'}, {'in_reply_to': 'm17'}]})
    with pytest.raises(PrivacyError):
        require_safe_data({'conversation': [{'text': 'm17'}]})
    with pytest.raises(PrivacyError):
        require_safe_data({'conversation': [{'id': 'arbitrary text'}]})


def test_v2_sessions_restore_across_the_spontaneous_first_prompt_revision():
    from iam_sra.natural_turn import VERSION
    original=ChatSession(bank(),synthetic=True)
    original.architecture_v2=True
    original.fn.strategy='model_led_fn'
    original.inference_configuration.update(fn_interview_strategy='model_led_fn',
        interviewer_prompt=VERSION)
    original.suggestion={'status':'suggested','level':5,'policy_version':'historical'}
    body=encode_session(original,generation=0,receipts={},pending=None,preview=None,retry=None)
    body['state']['inference_configuration']['interviewer_prompt']='fn-natural-turn-3.0.0'
    restored=ChatSession(bank(),synthetic=True)
    restored.architecture_v2=True
    restored.fn.strategy='model_led_fn'
    restored.inference_configuration.update(fn_interview_strategy='model_led_fn',
        interviewer_prompt=VERSION)
    restore_session(restored,body)
    assert restored.inference_configuration['interviewer_prompt']==VERSION
    assert restored.suggestion=={'status':'suggested','level':5,'policy_version':'historical'}


def test_forward_policy_restore_preserves_session_content_feedback_and_database_metadata(tmp_path):
    from iam_sra.natural_turn import VERSION
    original=ChatSession(bank(),synthetic=True)
    original.architecture_v2=True;original.fn.strategy='model_led_fn'
    original.inference_configuration.update(fn_interview_strategy='model_led_fn',interviewer_prompt=VERSION)
    question=original._assistant('What would you want to understand?')
    answer=original._user('I would want an open demonstration.',True,'answer',evidence_status='respondent_provided')
    answer['in_reply_to']=question['id']
    original.question_feedback={question['id']:{'question_number':1,'text':'Please keep this open-ended.',
        'provided':True,'evidence':False,'readiness_evidence':False,'training_eligible':False}}
    original.suggestion={'status':'suggested','level':5,'policy_version':'historical-scoring-policy',
        'explanation':'Historical completed assessment.'}
    original.initial_results={'profile':{'level':5,'policy_version':'historical-scoring-policy'}}
    original.participant_review={'step':'completed','preferred_level':4,'reason':'A synthetic preference.'}
    body=encode_session(original,generation=4,receipts={},pending=None,preview=None,retry=None)
    body['state']['inference_configuration']['interviewer_prompt']='fn-natural-turn-3.0.0'
    repo=SessionRepository(tmp_path/'forward-compatible.sqlite')
    created=1_700_000_000.0;owner=owner_key('synthetic-owner')
    repo.save(original.session_id,owner,created,0,body)
    rows=repo.load(ttl=10**9,max_age=10**9)
    assert len(rows)==1
    sid,stored_owner,stored_created,touched,version,stored_body=rows[0]
    restored=ChatSession(bank(),synthetic=True);restored.architecture_v2=True
    restored.fn.strategy='model_led_fn';restored.inference_configuration.update(
        fn_interview_strategy='model_led_fn',interviewer_prompt=VERSION)
    restore_session(restored,stored_body)
    assert (sid,stored_owner,stored_created,version)==(original.session_id,owner,created,0)
    assert [row['id'] for row in restored.messages]==[row['id'] for row in original.messages]
    assert restored.messages[-1]['in_reply_to']==question['id']
    assert restored.question_feedback==original.question_feedback
    assert restored.suggestion==original.suggestion
    assert restored.initial_results==original.initial_results
    assert restored.participant_review==original.participant_review
    assert restored.inference_configuration['interviewer_prompt']==VERSION
    assert touched>=created
