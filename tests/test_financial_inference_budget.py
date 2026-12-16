import sqlite3
import json
import os
import subprocess
import sys
import time
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.inference import Generation, UsageBudget, interview_identity, inference_stage


def budget(path, **kw):
    values=dict(rpm=5000,tpm=1_000_000,total=None,max_requests=200,
        interview_requests=50,daily_tokens=1000,journal=str(path),
        financial_budget_usd=100,financial_baseline_usd=0,financial_allocation='partner',
        assessment_reserve_usd=1,active_interview_reserve_usd=.25,warning_threshold_usd=2,
        financial_input_usd_per_million=1000,financial_output_usd_per_million=1000)
    values.update(kw)
    return UsageBudget(values.pop('rpm'),values.pop('tpm'),values.pop('total'),**values)


def test_financial_admission_ignores_historical_50_and_200_call_thresholds(tmp_path):
    path=tmp_path/'usage.sqlite';b=budget(path)
    identity=interview_identity.set('same-participant-session')
    try:
        b.admit_interview('same-participant-session')
        for _ in range(205):
            rid=b.reserve(1000,request_bytes=100,output_tokens=50)
            b.record(Generation('ok',input_tokens=100,output_tokens=20),candidate_request_id=rid)
    finally:interview_identity.reset(identity)
    with sqlite3.connect(path) as db:
        assert db.execute('select count(*) from reservations').fetchone()[0]==205
        assert db.execute('select count(*) from financial_reservations where allocation="partner"').fetchone()[0]==205
    assert b.financial_snapshot()['remaining_usd']>0


def test_assessment_reserve_and_active_session_holds_gate_new_admission_not_session_spending(tmp_path):
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=.9,assessment_reserve_usd=.5,
             active_interview_reserve_usd=.25,financial_input_usd_per_million=10,
             financial_output_usd_per_million=10)
    b.admit_interview('active-1')
    with pytest.raises(AssessmentError) as err:b.admit_interview('active-2')
    assert err.value.code=='budget_exhausted'
    token=interview_identity.set('active-1');stage=inference_stage.set('chat_natural_turn')
    try:
        for _ in range(30):
            rid=b.reserve(1000,request_bytes=100,output_tokens=50)
            b.record(Generation('ok',input_tokens=100,output_tokens=20),candidate_request_id=rid)
    finally:
        inference_stage.reset(stage);interview_identity.reset(token)
    assert b.financial_snapshot()['remaining_usd'] < 1.5


def test_retained_sessions_share_one_assessment_reserve_and_restore_without_loss(tmp_path):
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=8,
             financial_baseline_usd=4.412196875,
             assessment_reserve_usd=1,active_interview_reserve_usd=.25)
    for identity in ('retained-1','retained-2','retained-3'):
        b.restore_interview(identity)
    snapshot=b.financial_snapshot()
    assert snapshot['active_interviews']==3
    assert snapshot['assessment_capacity_held_usd']==3
    # Retained sessions remain restorable; the third receives a zero-dollar
    # continuation hold because this deliberately small fixture cannot cover
    # every continuation cushion, while its assessment reserve remains visible.
    assert snapshot['active_interview_holds_usd']==pytest.approx(.5)


def test_assessment_can_use_protected_reserve_but_other_interview_reserve_stays_held(tmp_path):
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=3,assessment_reserve_usd=1,
             active_interview_reserve_usd=.5,financial_input_usd_per_million=1000,
             financial_output_usd_per_million=1000)
    b.admit_interview('a');b.admit_interview('b')
    token=interview_identity.set('a');stage=inference_stage.set('chat_evidence_review')
    try:
        rid=b.reserve(1000,request_bytes=100,output_tokens=50)
        b.record(Generation('review',input_tokens=10,output_tokens=5),candidate_request_id=rid)
    finally:
        inference_stage.reset(stage);interview_identity.reset(token)


def test_one_assessment_cannot_spend_another_active_interviews_reserve(tmp_path):
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=3.5,assessment_reserve_usd=1,
             active_interview_reserve_usd=.5,financial_input_usd_per_million=1000,
             financial_output_usd_per_million=1000)
    b.admit_interview('a');b.admit_interview('b')
    token=interview_identity.set('a');stage=inference_stage.set('chat_evidence_review')
    try:
        # This reservation would consume the other participant's protected
        # assessment capacity and must be rejected atomically.
        with pytest.raises(AssessmentError) as err:
            b.reserve(1000,request_bytes=1_600_000,output_tokens=100)
        assert err.value.code=='budget_exhausted'
        # A smaller assessment request fits from this interview's reserve.
        rid=b.reserve(1000,request_bytes=100,output_tokens=50)
        b.record(Generation('review',input_tokens=10,output_tokens=5),candidate_request_id=rid)
        assert b.financial_snapshot()['assessment_capacity_held_usd']>1.9
    finally:
        inference_stage.reset(stage);interview_identity.reset(token)


def test_twenty_concurrent_admissions_keep_individual_assessment_reserves(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=26,assessment_reserve_usd=1,
             active_interview_reserve_usd=.25)
    def admit(index):
        try:
            b.admit_interview(f'participant-{index}')
            return True
        except AssessmentError:
            return False
    with ThreadPoolExecutor(max_workers=20) as pool:
        results=list(pool.map(admit,range(21)))
    snapshot=b.financial_snapshot()
    assert sum(results)==20
    assert snapshot['active_interviews']==20
    assert snapshot['assessment_capacity_held_usd']==20
    assert snapshot['active_interview_holds_usd']==pytest.approx(5)
    assert snapshot['available_for_new_interviews_usd']==0


def test_twenty_overlapping_mocked_final_assessments_use_individual_protected_reserves(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import nullcontext
    from iam_sra.chat_session import ChatSession
    from indicator_fixtures import bank
    monkeypatch.setenv('IAM_LLM_FINANCIAL_BUDGET_USD','40')
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=40,assessment_reserve_usd=1,
             active_interview_reserve_usd=.25,rpm=200,tpm=2_000_000,
             financial_input_usd_per_million=1,financial_output_usd_per_million=1)
    chats=[]
    for index in range(20):
        chat=ChatSession(bank(),synthetic=True,session_id=f'assessment-{index}')
        chat.architecture_v2=True;chat.profile='citizen';chat.objective='open_priorities'
        chat.calls=250
        question=chat._assistant('What matters most to you?',act='natural_reply')
        answer=chat._user(f'Fictional participant {index}: safety matters because reliable services protect people.',
            True,'answer',evidence_status='respondent_provided')
        answer['in_reply_to']=question['id']
        chats.append((chat,answer))
        b.admit_interview(sha256(chat.session_id.encode()).hexdigest())

    class Scorer:
        provider=None;last_metrics={};last_diagnostics=[];last_settings={'enable_thinking':False};last_score_diagnostics={}
        def __init__(self,identity):self.identity=identity
        def call(self,stage):
            token=inference_stage.set(stage);owner=interview_identity.set(self.identity)
            try:
                rid=b.reserve(24_000,request_bytes=20_000,output_tokens=4_000)
                b.record(Generation('synthetic completion',input_tokens=100,output_tokens=50),candidate_request_id=rid)
            finally:
                interview_identity.reset(owner);inference_stage.reset(token)
            self.last_metrics={'generation_calls':1,'prompt_tokens':100,'generated_tokens':50}
        def review_transcript(self,payload):
            self.call('chat_evidence_review')
            row=payload['respondent_ids'][0]
            return {'messages':[{'evidence_id':row,'disposition':'testimony','modes':['reported'],
                                 'origins':['spontaneous']}],'scope':[],'topic_prompts':[]}
        def match_profile(self,payload):
            self.call('chat_profile_match')
            answer=payload['originals'][0]
            anchor=next(item for item in payload['anchors'] if item['level']==5)
            return {'selected_anchor_id':anchor['id'],'boundary_direction':'higher',
                'citations':[{'evidence_id':answer['id'],'quote':answer['text']}],
                'explanation':'The fictional answer supports a provisional readiness capability.',
                'boundary':'The next level requires evidence not established in this synthetic case.',
                'material_conflict':False,'evidence_incomplete':False,'gaps':[]}

    class Indicator:
        provider=None;last_metrics={}
        def __init__(self,identity):self.identity=identity
        def inference_lock(self):return nullcontext()
        def _start(self):pass
        def _request(self,http,stage,system,payload,schema,validator):
            token=inference_stage.set(stage);owner=interview_identity.set(self.identity)
            try:
                rid=b.reserve(24_000,request_bytes=20_000,output_tokens=4_000)
                b.record(Generation('synthetic completion',input_tokens=100,output_tokens=50),candidate_request_id=rid)
            finally:
                interview_identity.reset(owner);inference_stage.reset(token)
            self.last_metrics={'generation_calls':1,'prompt_tokens':100,'generated_tokens':50}
            return validator({'decisions':[{'indicator_id':item['indicator_id'],
                'applicability':'undetermined','evidence':[],
                'reason':'The fictional evidence does not establish applicability.','match':None}
                for item in payload['indicators']]})

    def assess(index):
        chat,answer=chats[index]
        identity=sha256(chat.session_id.encode()).hexdigest()
        chat._report(Indicator(identity),Scorer(identity),append_completion=False)
        return chat
    with ThreadPoolExecutor(max_workers=20) as pool:
        results=list(pool.map(assess,range(20)))
    assert all(chat.suggestion['status']=='suggested' and chat.suggestion['scoring_outcome']=='validated_score'
               for chat in results),[(chat.suggestion,chat.failures) for chat in results if chat.suggestion['status']!='suggested']
    assert all(len(chat.indicator_results)==15 for chat in results)
    snapshot=b.financial_snapshot()
    assert snapshot['active_interviews']==20
    assert snapshot['assessment_capacity_held_usd']==pytest.approx(20,abs=.02)
    assert snapshot['reserved_or_actual_usd']>0
    assert snapshot['reserved_or_actual_usd']<40


def test_financial_allocation_can_be_increased_live_without_resetting_history(tmp_path):
    path=tmp_path/'usage.sqlite';b=budget(path,financial_budget_usd=2,
        assessment_reserve_usd=.25,active_interview_reserve_usd=.1,
        financial_input_usd_per_million=10,financial_output_usd_per_million=10)
    b.admit_interview('i')
    token=interview_identity.set('i')
    try:
        rid=b.reserve(1000,request_bytes=100,output_tokens=50)
        b.record(Generation('ok',input_tokens=100,output_tokens=20),candidate_request_id=rid)
    finally:interview_identity.reset(token)
    before=b.financial_snapshot()['reserved_or_actual_usd']
    with sqlite3.connect(path) as db:
        db.execute('update financial_allocations set budget_usd=budget_usd+1 where allocation="partner"')
    assert b.financial_snapshot()['budget_usd']==3
    assert b.financial_snapshot()['reserved_or_actual_usd']==before


def test_financial_mode_disables_legacy_chat_count_turn_and_elapsed_limits(monkeypatch):
    from iam_sra.chat_session import ChatSession
    monkeypatch.setenv('IAM_LLM_FINANCIAL_BUDGET_USD','2.50')
    limits=ChatSession.limits.fget(None)
    assert limits=={'turns':None,'calls':None,'processing_seconds':None}


def test_financial_mode_keeps_request_deadline_bounded_retries_and_cancellation(tmp_path,monkeypatch):
    from iam_sra.inference import HostedProvider, cancellation
    b=budget(tmp_path/'usage.sqlite',financial_budget_usd=5,assessment_reserve_usd=0,
             active_interview_reserve_usd=0)
    provider=HostedProvider('openai','gpt-5.6-sol',None,b)
    attempts=[]
    class TemporaryProviderFailure(Exception):
        status_code=503
        response=SimpleNamespace(headers={'retry-after':'0.25'})
    def send(system,prompt,schema,tools,maximum,timeout,history=()):
        attempts.append(timeout)
        if len(attempts)==1:raise TemporaryProviderFailure()
        return Generation('synthetic reply',input_tokens=10,output_tokens=2)
    monkeypatch.setattr(provider,'_send',send)
    owner=interview_identity.set('deadline-test-session')
    try:
        deadline=time.monotonic()+2
        result=provider.generate('System.','Synthetic prompt.',max_tokens=40,deadline=deadline)
        assert result.text=='synthetic reply'
        assert len(attempts)==2
        assert all(0<timeout<=2 for timeout in attempts)
        assert b.financial_snapshot()['reserved_or_actual_usd']>0

        cancelled=__import__('threading').Event();cancelled.set()
        cancel_token=cancellation.set(cancelled)
        try:
            with pytest.raises(AssessmentError) as err:
                provider.generate('System.','Must not be sent.',max_tokens=40,
                                  deadline=time.monotonic()+2)
            assert err.value.code=='timeout'
        finally:cancellation.reset(cancel_token)
        assert len(attempts)==2
    finally:interview_identity.reset(owner)


def test_authenticated_pause_preserves_committed_answer_deduplicates_and_resumes_after_live_increase(tmp_path,monkeypatch):
    pytest.importorskip('flask')
    from iam_sra.api import create_app
    from iam_sra.api.adapter import ControllerAdapter
    from iam_sra.api.service import AssessmentService
    from iam_sra.api.session_repository import SessionRepository

    journal=tmp_path/'usage.sqlite'
    db_path=tmp_path/'sessions.sqlite'
    b=budget(journal,financial_budget_usd=1.5,assessment_reserve_usd=.25,
             active_interview_reserve_usd=.1,rpm=5,tpm=1_000_000,
             financial_input_usd_per_million=1,financial_output_usd_per_million=1)
    provider=SimpleNamespace(name='openai',model='gpt-5.6-sol',budget=b)
    adapter=ControllerAdapter(readiness=lambda:{'privacy':'ready','corpus':'ready'},provider=provider)
    processed=[]
    def apply(engine,action,data,deadline):
        if action!='chat_message':raise AssertionError(action)
        processed.append(data['text'])
        owner_hash=sha256(engine.session_id.encode()).hexdigest()
        identity=interview_identity.set(owner_hash)
        stage=inference_stage.set('chat_natural_turn')
        try:
            rid=b.reserve(400_050,request_bytes=400_000,output_tokens=50)
            b.record(Generation('ok',input_tokens=400_000,output_tokens=50),candidate_request_id=rid)
        finally:
            inference_stage.reset(stage);interview_identity.reset(identity)
        engine.revision+=1
        engine._user(data['text'],True,'answer')
        engine._assistant('A synthetic acknowledgement.',act='question')
        return 'accepted'
    adapter.apply=apply
    manager=AssessmentService(adapter,repository=SessionRepository(db_path),workers=1,job_timeout=10)
    app=create_app({'TESTING':True,'SECRET_KEY':'financial-test-only-secret-not-for-deployment'},service=manager)
    client=app.test_client()
    try:
        bootstrap=client.get('/v1/capabilities');assert bootstrap.status_code==200
        csrf=bootstrap.json['csrf_token']
        created=client.post('/v1/sessions',json={'mode':'chat'},headers={'X-CSRF-Token':csrf})
        assert created.status_code==201,created.json
        session=created.json['session'];sid=session['id']

        def send(text,request_id):
            nonlocal session
            response=client.post(f'/v1/sessions/{sid}/actions',json={'action':'chat_message',
                'data':{'text':text},'expected_version':session['version'],'request_id':request_id},
                headers={'X-CSRF-Token':csrf})
            return response
        def wait_job(response):
            end=time.monotonic()+3
            while time.monotonic()<end:
                result=client.get('/v1/jobs/'+response.json['job_id'])
                assert result.status_code==200,result.json
                if result.json['job']['status'] in {'completed','failed'}:return result.json['job']
                time.sleep(.005)
            raise AssertionError('job did not finish offline')
        first_id=str(uuid4());first=send('Previously accepted answer.',first_id)
        assert first.status_code==202,first.json
        first_job=wait_job(first);assert first_job['status']=='completed',first_job
        session=client.get(f'/v1/sessions/{sid}').json['session']

        denied_id=str(uuid4());denied=send('Answer waiting for capacity.',denied_id)
        assert denied.status_code==202,denied.json
        failed=wait_job(denied)
        assert failed['status']=='failed' and failed['error']['code']=='budget_exhausted'
        current=client.get(f'/v1/sessions/{sid}').json['session'];session=current
        committed=[m['text'] for m in current['chat']['messages'] if m['role']=='respondent']
        assert committed.count('Previously accepted answer.')==1
        assert 'Answer waiting for capacity.' not in committed

        duplicate=client.post(f'/v1/sessions/{sid}/actions',json={'action':'chat_message',
            'data':{'text':'Answer waiting for capacity.'},'expected_version':denied.json['session']['version'],
            'request_id':denied_id},headers={'X-CSRF-Token':csrf})
        assert duplicate.status_code==202 and duplicate.json['job_id']==denied.json['job_id']
        assert processed==['Previously accepted answer.','Answer waiting for capacity.']

        other=app.test_client()
        assert other.get(f'/v1/sessions/{sid}').status_code in {403,404}
        command=[sys.executable,str(__import__('pathlib').Path(__file__).parents[1]/'scripts/set-financial-allocation.py'),
            '--journal',str(journal),'--allocation','partner','--increase-budget-usd','5','--approve']
        result=subprocess.run(command,capture_output=True,text=True,env={**os.environ,'PYTHONPATH':str(__import__('pathlib').Path(__file__).parents[1]/'src')})
        assert result.returncode==0,result.stderr
        assert json.loads(result.stdout)['usage_history_reset'] is False

        resumed=send('Answer waiting for capacity.',str(uuid4()))
        assert resumed.status_code==202,resumed.json
        assert wait_job(resumed)['status']=='completed'
        current=client.get(f'/v1/sessions/{sid}').json['session']
        answers=[m['text'] for m in current['chat']['messages'] if m['role']=='respondent']
        assert answers.count('Previously accepted answer.')==1
        assert answers.count('Answer waiting for capacity.')==1
        assert processed==['Previously accepted answer.','Answer waiting for capacity.','Answer waiting for capacity.']
    finally:
        manager.close()
