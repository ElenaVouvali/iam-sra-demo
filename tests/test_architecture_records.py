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
from iam_sra.api.session_kind import chat_session
from iam_sra.api.session_repository import SessionRepository
from iam_sra.assessment import AssessmentError
from iam_sra.api.errors import APIError
from iam_sra.chat_session import ChatSession
from iam_sra.fn_indicator_report import validate_batch
from iam_sra.inference import MockProvider
from iam_sra import interview_recovery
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
                             capacity=64, workers=4, queue_size=64, **options)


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
        with ThreadPoolExecutor(max_workers=10) as pool:
            submitted = list(pool.map(submit, enumerate(browsers)))
        expected = {sid: value for sid, value, _ in submitted}
        jobs = [job for _, _, job in submitted]
        wait_jobs(service, jobs)
        cookie_values = [b.client.get_cookie('iam_sra_owner').value for b in browsers]
        assert all(service.jobs[j].status == 'completed' for j in jobs)
        assert 1 <= peak <= 4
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


def test_export_reconstruction_claim_resumes_once_with_original_context(tmp_path, monkeypatch):
    monkeypatch.setattr(interview_recovery,'require_clean',lambda _text:None)
    export={'export_profile':'participant_conversation','session_id':'old-sid','classification':'synthetic',
      'conversation':{'profile':'citizen','depth':'short','stage':'review','assisted':False,
        'messages':[
          {'id':'m1','role':'assistant','text':'What would you want to know?','act':'question','active':True},
          {'id':'m2','role':'respondent','text':'I would like to know how it would work.','act':'answer','active':True,'in_reply_to':'m1'},
          {'id':'m3','role':'assistant','text':'Operational failure notice.','act':'failure','active':True},
          {'id':'m4','role':'respondent','text':'How can I retry?','act':'answer','active':True,'in_reply_to':'m1'},
          {'id':'m5','role':'assistant','text':'Summary confirmation.','act':'summary','active':True}],
        'question_feedback':{'m1':{'question_number':1,'text':'Please clarify this question.','provided':True,
          'evidence':False,'readiness_evidence':False,'training_eligible':False}},
        'suggestion':{'status':'unavailable','level':None,'explanation':'budget exhausted'},
        'initial_suggestion':None,'participant_review':None,'summary':[],
        'completion':{'partial':True,'termination_reason':'respondent_finish_partial'}}}
    path=tmp_path/'participant.jsonl';path.write_text(json.dumps(export)+'\n')
    payload=interview_recovery.load_export(path,expected_session_id='old-sid',resume_after_id='m2')
    payload['recovery_record_id']='test-recovery'
    adapter=SyntheticAdapter()
    service=new_service(tmp_path,adapter)
    try:
        token,token_hash=interview_recovery.new_credential()
        service.repository.create_recovery_claim(token_hash,payload,time.time()+300)
        claimed=service.claim_recovery('owner-one',token_hash)
        sid=claimed['id']
        assert claimed['version']==0 and claimed['chat']['recovery_pending_resume'] is True
        with service.repository._db() as db:
            body=json.loads(db.execute('select body from fn_session where id=?',(sid,)).fetchone()[0])
            assert db.execute('pragma user_version').fetchone()[0]==2
        from iam_sra.api.session_repository import SESSION_FIELDS
        assert body['schema_version']==3 and set(body['state'])==SESSION_FIELDS
        assert body['state']['developer_notes']['_iam_sra_recovery_state']['recovery_pending_resume'] is True
        chat=chat_session(service.records[sid].engine)
        assert [row['id'] for row in chat.messages[:5]]==['m1','m2','m3','m4','m5']
        assert chat.question_feedback['m1']['text']=='Please clarify this question.'
        assert chat.view()['messages'][3]['act']=='answer'
        assert chat.initial_results[0]['suggestion']['status']=='unavailable'
        live=chat._request(chat.recovery_resume_after and chat.messages[1]['text'])['conversation']
        assert [row['content'] for row in live]==['What would you want to know?','I would like to know how it would work.']
        with pytest.raises(APIError) as error:
            service.read(sid,'owner-two')
        assert error.value.code=='not_found'
        with pytest.raises(APIError) as error:
            service.claim_recovery('owner-two',token_hash)
        assert error.value.code=='not_found'
        response=service.submit(sid,'owner-one',{'action':'chat_resume','expected_version':0,
          'request_id':str(uuid4()),'data':{}})
        assert response[0]==202
        wait_jobs(service,[response[1]['job_id']])
        assert service.jobs[response[1]['job_id']].status=='completed'
        chat=chat_session(service.records[sid].engine)
        result=service.read(sid,'owner-one')
        assert result['chat']['recovery_pending_resume'] is False
        assert [row['id'] for row in chat.messages[:5]]==['m1','m2','m3','m4','m5']
        assert [row['id'] for row in chat.messages].count('m2')==1
        assert chat.messages[-1]['id']=='m6' and chat.messages[-1]['role']=='assistant'
        assert len(chat.messages)==6
        assert not service.repository.recovery_claim_valid(token_hash)
    finally:
        service.close()


def test_hosted_recovery_claim_bootstrap_and_csrf_flow(tmp_path,monkeypatch):
    import iam_sra.api as api
    from iam_sra.api.session_repository import SessionRepository
    from iam_sra.interview_recovery import new_credential
    repository=SessionRepository(tmp_path/'recovery.sqlite')
    credential,digest=new_credential()
    repository.create_recovery_claim(digest,{'original_session_id':'source-session'},time.time()+300)
    class Provider:
        name='openai';model='gpt-5.6-sol'
    provider=Provider()
    class Adapter:
        def __init__(self):self.provider=provider;self.fixture=False
        def readiness(self):return {'privacy':'test-ready'}
        def onboarding(self):return {}
    adapter=Adapter()
    class Manager:
        def __init__(self):self.repository=repository;self.adapter=adapter
        def close(self):pass
        def owned_sessions(self,_owner):return []
        def claim_recovery(self,owner,token_hash):
            payload=repository.recovery_payload(token_hash)
            if payload and payload.get('recovery_kind')=='session_access':
                sid=payload['session_id']
                with repository._db() as db:
                    previous,version=db.execute('select owner_hash,session_version from fn_session where id=?',(sid,)).fetchone()
                from iam_sra.api.session_repository import owner_key
                next_version=repository.rebind_session_owner(token_hash,sid,owner_key(owner),previous,version)
                if next_version is None:raise APIError('not_found',404)
                return {'id':sid,'version':next_version,'owner':owner}
            if repository.claim_recovery(token_hash) is None:raise APIError('not_found',404)
            return {'id':'recovered-session','owner':owner}
    manager=Manager()
    monkeypatch.setattr(api,'ControllerAdapter',lambda **_kwargs:adapter)
    monkeypatch.setattr(api,'AssessmentService',lambda *_args,**_kwargs:manager)
    monkeypatch.setattr('iam_sra.inference.make_provider',lambda:provider)
    monkeypatch.setenv('IAM_SRA_SYNTHETIC_ACCESS_TOKEN','ordinary-shared-access-token-that-is-not-the-recovery-code')
    app=api.create_app({'TESTING':True,'SECRET_KEY':'test-only-recovery-cookie-secret-at-least-32','SESSION_COOKIE_SECURE':True})
    client=app.test_client()
    opened=client.get('/v1/capabilities',headers={'Authorization':'Bearer '+credential})
    assert opened.status_code==200,opened.json
    assert 'Secure' in opened.headers['Set-Cookie']
    # ChatConversation initializes its API state after AccessGate's first
    # successful capability check, reusing the secure cookie without the code.
    initialized=client.get('/v1/capabilities')
    assert initialized.status_code==200
    csrf=initialized.json['csrf_token']
    claimed=client.post('/v1/recovery/claim',json={'credential':credential},headers={'X-CSRF-Token':csrf})
    assert claimed.status_code==201 and claimed.json['session']['id']=='recovered-session'
    assert not repository.recovery_claim_valid(digest)
    replay=client.post('/v1/recovery/claim',json={'credential':credential},headers={'X-CSRF-Token':csrf})
    assert replay.status_code==404
    other=app.test_client()
    assert other.get('/v1/capabilities',headers={'Authorization':'Bearer '+credential}).status_code==403

    # A reusable recovery credential rebinds the same session owner each time;
    # it never creates another transcript or restores an import payload.
    from iam_sra.api.session_repository import owner_key
    sid='existing-recovery-session'; now=time.time()
    state={'withdrawn':False,'stage':'conversation','profile':'citizen','developer_notes':{'_iam_sra_recovery_state':{
        'reconstruction_provenance':{'original_session_id':'approved-source'}}}}
    body={'state':state,'pending':None,'preview':None,'retry':None}
    with repository._db() as db:
        db.execute('insert into fn_session (id,owner_hash,created_at,updated_at,touched_at,session_version,body) values (?,?,?,?,?,?,?)',
            (sid,owner_key('prior-owner'),now,now,now,0,json.dumps(body)))
    reusable='reusable-session-access-code-for-this-test'
    reusable_hash=__import__('hashlib').sha256(reusable.encode()).hexdigest()
    repository.create_session_access_claim(reusable_hash,sid,now+300)
    first_browser=app.test_client()
    first_open=first_browser.get('/v1/capabilities',headers={'Authorization':'Bearer '+reusable})
    assert first_open.status_code==200
    first_csrf=first_browser.get('/v1/capabilities').json['csrf_token']
    first_claim=first_browser.post('/v1/recovery/claim',json={'credential':reusable},headers={'X-CSRF-Token':first_csrf})
    assert first_claim.status_code==201 and first_claim.json['session']['id']==sid
    second_browser=app.test_client()
    second_open=second_browser.get('/v1/capabilities',headers={'Authorization':'Bearer '+reusable})
    assert second_open.status_code==200
    second_csrf=second_browser.get('/v1/capabilities').json['csrf_token']
    second_claim=second_browser.post('/v1/recovery/claim',json={'credential':reusable},headers={'X-CSRF-Token':second_csrf})
    assert second_claim.status_code==201 and second_claim.json['session']['id']==sid
    with repository._db() as db:
        assert db.execute('select count(*) from fn_session where id=?',(sid,)).fetchone()[0]==1
    assert repository.recovery_claim_valid(reusable_hash)


def test_reusable_recovery_credential_rebinds_one_existing_session(tmp_path):
    service=new_service(tmp_path)
    try:
        created=service.create('original-browser','chat')
        sid=created['id'];record=service.records[sid]
        chat=record.engine
        chat.profile='citizen';chat.reconstruction_provenance={'original_session_id':'approved-export'}
        chat.recovery_pending_resume=True;chat.recovery_resume_after='m1'
        record.version+=1;record.view=service.adapter.present(chat,sid,record.version)
        record.view['version']=record.version;service._persist(record)
        token_hash='d'*64
        service.repository.create_session_access_claim(token_hash,sid,time.time()+300)
        assert service.repository.recovery_claim_valid(token_hash)

        first=service.claim_recovery('first-browser',token_hash)
        assert first['id']==sid and first['version']==record.version
        assert len(service.records)==1
        with pytest.raises(APIError):service.read(sid,'original-browser')
        assert service.read(sid,'first-browser')['id']==sid

        second=service.claim_recovery('participant-browser',token_hash)
        assert second['id']==sid and second['version']==first['version']+1
        assert len(service.records)==1
        with pytest.raises(APIError):service.read(sid,'first-browser')
        assert service.read(sid,'participant-browser')['id']==sid
        assert service.repository.recovery_claim_valid(token_hash)

        assert service.repository.revoke_recovery_claim(token_hash)
        assert not service.repository.recovery_claim_valid(token_hash)
        with pytest.raises(APIError):service.claim_recovery('another-browser',token_hash)
    finally:service.close()
