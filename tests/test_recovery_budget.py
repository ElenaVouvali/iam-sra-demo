import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from iam_sra import interview_recovery
from iam_sra.api.session_repository import SessionRepository
from iam_sra.assessment import AssessmentError
from iam_sra.inference import Generation, UsageBudget, interview_identity, interview_allocation
from iam_sra.chat_session import ChatSession


def exported_record():
    messages=[
        {'id':'m1','role':'assistant','text':'Question one?','act':'question','active':True},
        {'id':'m2','role':'respondent','text':'My substantive answer.','act':'answer','active':True,'in_reply_to':'m1'},
        {'id':'m3','role':'assistant','text':'I could not prepare a reply.','act':'failure','active':True,'in_reply_to':'m1'},
        {'id':'m4','role':'respondent','text':'How can I retry?','act':'answer','active':True,'in_reply_to':'m1'},
        {'id':'m5','role':'assistant','text':'Please say no changes.','act':'summary','active':True},
    ]
    return {'export_profile':'participant_conversation','session_id':'old-sid','classification':'synthetic',
        'conversation':{'profile':'citizen','depth':'short','stage':'review','assisted':False,'messages':messages,
          'question_feedback':{'m1':{'question_number':1,'text':'Clear question.','provided':True,'evidence':False,
             'readiness_evidence':False,'training_eligible':False}},'suggestion':{'status':'unavailable','level':None,
             'explanation':'Assessment unavailable','gaps':['budget']},'initial_suggestion':None,'participant_review':None,
             'summary':[],'completion':{'partial':True,'termination_reason':'respondent_finish_partial'}}}


def test_export_projection_preserves_rows_and_marks_operational_suffix(tmp_path,monkeypatch):
    monkeypatch.setattr(interview_recovery,'require_clean',lambda _text:None)
    path=tmp_path/'source.jsonl'
    path.write_text(json.dumps(exported_record())+'\n')
    value=interview_recovery.load_export(path,expected_session_id='old-sid',resume_after_id='m2')
    assert [row['id'] for row in value['messages']]==['m1','m2','m3','m4','m5']
    assert value['messages'][1]['evidence_status']=='candidate_unreviewed'
    assert value['messages'][3]['evidence_status']=='interaction_only'
    assert value['messages'][3]['act']=='retry_request'
    assert value['messages'][3]['reconstructed_original_act']=='answer'
    assert value['question_feedback']['m1']['text']=='Clear question.'
    assert value['source_message_count']==5 and value['feedback_count']==1


def test_reconstruction_keeps_historical_assessment_and_starts_claim_resume():
    chat=SimpleNamespace(profile=None,depth=None,assisted=None,messages=[],question_feedback={},_screening_receipts=set(),
       stage=None,partial=None,stop_reason='old',review_step='old',failed_turn_id='old',pending_comparison={},
       pending_explanation=True,pending_correction={},participant_review={},suggestion={},indicator_results=[1],
       assessment_evidence_review={},revision=0,calls=0,execution_turns=[1],failures=[1],reviewer_feedback=None,initial_results=[])
    payload={'profile':'citizen','depth':'short','assisted':False,'messages':[{'id':'m1','role':'respondent','text':'x'}],
      'question_feedback':{'m8':{'text':'saved'}},'screening_receipts':[],'resume_after_id':'m1',
      'source_message_count':58,'feedback_count':1,'original_session_id':'old','export_sha256':'abc',
      'old_stage':'review','old_completion':{'partial':True},'old_participant_review':None,
      'old_summary':[],'old_suggestion':{'status':'unavailable','level':None}}
    interview_recovery.restore_projection(chat,payload,recovery_id='rid',implementation_version='test')
    assert chat.stage=='conversation' and chat.partial is False
    assert chat.recovery_pending_resume and chat.recovery_resume_after=='m1'
    assert chat.suggestion is None and chat.participant_review is None and chat.indicator_results==[]
    assert chat.initial_results[0]['suggestion']['status']=='unavailable'
    assert chat.question_feedback['m8']['text']=='saved'
    assert chat.reconstruction_provenance['source_message_count']==58


def test_recovery_claim_is_single_use_and_payload_is_erased_on_claim(tmp_path):
    repo=SessionRepository(tmp_path/'sessions.sqlite')
    payload={'transcript':['private'],'original_session_id':'source-session','export_sha256':'abc'}
    token_hash='a'*64
    repo.create_recovery_claim(token_hash,payload,time.time()+300)
    with pytest.raises(ValueError,match='already has an active or claimed recovery'):
        repo.create_recovery_claim('b'*64,{**payload,'export_sha256':'different-export'},time.time()+300)
    assert repo.recovery_payload(token_hash)==payload
    assert repo.consume_recovery_and_save(token_hash,'new-session','owner-hash',time.time(),0,{'body':'snapshot'})
    assert not repo.recovery_claim_valid(token_hash)
    assert repo.recovery_payload(token_hash) is None
    assert not repo.consume_recovery_and_save(token_hash,'other-session','other-owner',time.time(),0,{'body':'snapshot'})
    with repo._db() as db:
        assert db.execute('select payload from fn_recovery_claim where token_hash=?',(token_hash,)).fetchone()[0]=='{}'
    with pytest.raises(ValueError,match='already has an active or claimed recovery'):
        repo.create_recovery_claim('c'*64,payload,time.time()+300)
    repo.delete('new-session')
    repo.create_recovery_claim('c'*64,payload,time.time()+300)


def make_financial_budget(path, *, rpm=5):
    return UsageBudget(rpm,100000,None,max_requests=None,interview_requests=None,daily_tokens=None,
        journal=str(path),financial_budget_usd=2,financial_baseline_usd=0,
        input_price_per_million=1000,output_price_per_million=1000,
        assessment_reserve_usd=1.5,allocation='public',interview_budget_usd=2,
        interview_assessment_reserve_usd=.5)


def test_financial_reservation_protects_assessment_headroom_and_settles(tmp_path):
    path=tmp_path/'usage.sqlite'
    budget=make_financial_budget(path)
    token=interview_identity.set('historical-session-hash')
    try:
        with pytest.raises(AssessmentError) as error:
            budget.reserve(1100,max_output=100,stage='chat_natural_turn')
        assert error.value.code=='budget'
        reservation=budget.reserve(1100,max_output=100,stage='chat_profile_match')
        assert reservation is not None
        budget.record(Generation('ok',10,5),reservation)
    finally:
        interview_identity.reset(token)
    with sqlite3.connect(path) as db:
        row=db.execute('select reserved_usd,actual_usd,input_tokens,output_tokens,status from financial_reservations').fetchone()
    assert row[0]>row[1] and row[1]>0 and row[2:]==(10,5,'settled')


def test_financial_reservation_applies_long_context_surcharge_conservatively(tmp_path):
    budget=UsageBudget(5,400000,None,max_requests=None,interview_requests=None,daily_tokens=None,
        journal=str(tmp_path/'usage.sqlite'),financial_budget_usd=1000,financial_baseline_usd=0,
        input_price_per_million=1000,output_price_per_million=1000,
        assessment_reserve_usd=1.5,allocation='public',interview_budget_usd=1000,
        interview_assessment_reserve_usd=.5)
    token=interview_identity.set('long-context')
    try:
        reservation=budget.reserve(273_001,max_output=1_000,stage='chat_profile_match')
    finally:
        interview_identity.reset(token)
    with sqlite3.connect(tmp_path/'usage.sqlite') as db:
        reserved=db.execute('select reserved_usd from financial_reservations where id=?',(reservation,)).fetchone()[0]
    assert reserved==pytest.approx(545.502)


def test_rolling_limit_is_shared_across_budget_instances(tmp_path):
    path=tmp_path/'usage.sqlite'
    first=make_financial_budget(path,rpm=1)
    second=make_financial_budget(path,rpm=1)
    token=interview_identity.set('same-interview-hash')
    try:
        first.reserve(100,max_output=10,stage='chat_profile_match')
        with pytest.raises(AssessmentError) as error:
            second.reserve(100,max_output=10,stage='chat_profile_match')
        assert error.value.code=='service_busy'
    finally:
        interview_identity.reset(token)


def test_recovery_dollar_allocation_isolated_from_public_legacy_caps(tmp_path):
    path=tmp_path/'usage.sqlite'
    budget=UsageBudget(10,100000,1000,max_requests=1,interview_requests=1,daily_tokens=1000,
        journal=str(path),recovery_budget_usd=3,recovery_assessment_reserve_usd=1.5,
        recovery_interview_budget_usd=3,recovery_interview_assessment_reserve_usd=1.5,
        prices=(1000,1000),input_price_per_million=1000,output_price_per_million=1000)
    token=interview_identity.set('ordinary')
    try:
        budget.reserve(100,max_output=10)
        with pytest.raises(AssessmentError):
            budget.reserve(100,max_output=10)
    finally:
        interview_identity.reset(token)
    allocation=interview_allocation.set('recovery')
    identity=interview_identity.set('original-session-hash')
    try:
        recovery_id=budget.reserve(1500,max_output=10,stage='chat_natural_turn')
        assert recovery_id is not None
        with pytest.raises(AssessmentError) as error:
            budget.reserve(1500,max_output=10,stage='chat_natural_turn')
        assert error.value.code=='budget'
    finally:
        interview_identity.reset(identity)
        interview_allocation.reset(allocation)
    with sqlite3.connect(path) as db:
        assert db.execute('select count(*) from reservations').fetchone()[0]==1
        assert db.execute("select count(*) from financial_reservations where allocation='recovery'").fetchone()[0]==1
        assert db.execute('select count(*) from rolling_reservations').fetchone()[0]==2
    assert budget.snapshot()['recovery_reserved_or_actual_usd']==pytest.approx(1.5)


def test_provider_factory_accepts_recovery_finance_without_changing_public_budget_mode(monkeypatch,tmp_path):
    from iam_sra import inference
    class SDK:
        def __init__(self,**_kwargs): pass
    monkeypatch.setattr('openai.OpenAI',SDK)
    for key,value in {
        'IAM_LLM_PROVIDER':'openai','IAM_OPENAI_MODEL':'gpt-5.6-sol','OPENAI_API_KEY':'synthetic-test-key',
        'IAM_HOSTED_USAGE_MODE':'synthetic_private','IAM_SRA_HOSTED_SYNTHETIC_OPT_IN':'1',
        'IAM_CHAT_SYNTHETIC_REHEARSAL':'1','IAM_LLM_USAGE_JOURNAL':str(tmp_path/'usage.sqlite'),
        'IAM_LLM_TEST_TOKEN_BUDGET':'6000000',
        'IAM_LLM_INPUT_USD_PER_MILLION_TOKENS':'10','IAM_LLM_OUTPUT_USD_PER_MILLION_TOKENS':'45',
        'IAM_LLM_RECOVERY_BUDGET_USD':'10','IAM_LLM_RECOVERY_ASSESSMENT_RESERVE_USD':'2',
        'IAM_LLM_RECOVERY_INTERVIEW_BUDGET_USD':'5',
        'IAM_LLM_RECOVERY_INTERVIEW_ASSESSMENT_RESERVE_USD':'1',
    }.items(): monkeypatch.setenv(key,value)
    monkeypatch.delenv('IAM_LLM_FINANCIAL_BUDGET_USD',raising=False)
    provider=inference.make_provider()
    assert provider.budget.recovery_budget_usd==10
    assert provider.budget.recovery_interview_budget_usd==5
    assert provider.budget.recovery_assessment_reserve_usd==2
    assert provider.budget.recovery_interview_assessment_reserve_usd==1
    assert provider.budget.input_price_per_million==10
    assert provider.budget.output_price_per_million==45
    assert provider.budget.financial_mode is False
    assert provider.budget.max_requests==200
    assert provider.budget.interview_requests==60


def test_financial_allocation_replaces_fixed_session_call_and_turn_ceilings(monkeypatch):
    monkeypatch.setenv('IAM_LLM_FINANCIAL_BUDGET_USD','5')
    limits=ChatSession.limits.fget(None)
    assert limits['calls'] is None
    assert limits['turns'] is None
    assert limits['processing_seconds']>0


def test_recovery_financial_allocation_replaces_only_reconstructed_session_caps(monkeypatch):
    monkeypatch.delenv('IAM_LLM_FINANCIAL_BUDGET_USD',raising=False)
    monkeypatch.setenv('IAM_LLM_RECOVERY_BUDGET_USD','10')
    recovered=ChatSession.limits.fget(SimpleNamespace(reconstruction_provenance={'original_session_id':'source'}))
    ordinary=ChatSession.limits.fget(SimpleNamespace(reconstruction_provenance=None))
    assert recovered['calls'] is None and recovered['turns'] is None
    assert ordinary['calls']==64 and ordinary['turns']==96


def test_legacy_mode_keeps_existing_guardrails_until_financial_allocation_is_approved(monkeypatch):
    monkeypatch.delenv('IAM_LLM_FINANCIAL_BUDGET_USD',raising=False)
    limits=ChatSession.limits.fget(None)
    assert limits['calls']==int(__import__('os').getenv('IAM_CHAT_MAX_CALLS','64'))
    assert limits['turns']==int(__import__('os').getenv('IAM_CHAT_MAX_TURNS','96'))
