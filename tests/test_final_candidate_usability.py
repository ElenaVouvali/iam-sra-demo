"""Eva's concrete cases and protected-data boundaries; all examples fictional."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS
import pytest
from iam_sra import privacy
from iam_sra.chat_session import ChatSession, participant_review_intent, direct_intent
from iam_sra.knowledge_tool import search_tool, expand_authorised_aliases, validate_local_collection
from indicator_fixtures import bank


@pytest.fixture
def candidate(monkeypatch):
    monkeypatch.setattr(privacy,'proportionate_candidate_policy',lambda:True)
    monkeypatch.setattr(privacy,'VERSION',privacy.CANDIDATE_VERSION)
    monkeypatch.setattr('iam_sra.chat_session.PRIVACY_VERSION',privacy.CANDIDATE_VERSION)


@pytest.mark.parametrize('text',[
 'they were part of our PUMS discussion','do you know what PUMPS is?','do you know what pumps is?',
 'SUMP SUMPs IAM UAM UAS U-space BVLOS SORA TRL ORL CRL',
 'Comune di Milano and the European Commission','Hospital São José receives blood and laboratory samples.',
 'A patient, resident or worker may be affected by a hypothetical accident.',
 'Our role is planning technical component integration for a fictional QZTX interface.',
 'Piano Urbano della Mobilità Sostenibile','Madrid, Milan, Coimbra','Medicines need reliable healthcare logistics.'
])
def test_ordinary_content_is_not_rewritten(candidate,monkeypatch,text):
    monkeypatch.setattr(privacy,'detector',lambda:(_ for _ in ()).throw(AssertionError('Broad NER must not run')))
    assert privacy.require_clean(text)==text
    assert privacy.require_safe_data({'text':text})=={'text':text}


@pytest.mark.parametrize('text',[
 'Email me at alice@example.org','Call me at +1 202 555 0123',
 'I live at 42 Example Street.','my password is synthetic-secret-xyz',
 'patient ID is PT-12345','patient Alice Example was diagnosed with HIV.',
 'my name is Alice Example','my bank account is 123456789012',
 '4111 1111 1111 1111','Bearer abcdefghijklmnopqrstuvwxyz',
])
def test_actual_protected_formats_fail_without_preview(candidate,text):
    with pytest.raises(privacy.PrivacyError) as error:privacy.require_clean(text)
    assert error.value.preview is None
    assert text not in str(error.value)
    with pytest.raises(privacy.PrivacyError):privacy.require_safe_data({'messages':[{'text':text}]})


def test_policy_cannot_be_enabled_outside_private_scope(monkeypatch):
    monkeypatch.setenv('IAM_PRIVATE_SYNTHETIC_PRIVACY_POLICY',privacy.CANDIDATE_VERSION)
    monkeypatch.delenv('IAM_CHAT_SYNTHETIC_REHEARSAL',raising=False)
    with pytest.raises(ValueError):privacy.proportionate_candidate_policy()


@pytest.mark.parametrize('query',['What is PUMS?','Che cosa significa PUMS?','Piano urbano della mobilita sostenibile','What does PUMPS mean?','What are SUMPs?'])
def test_authorised_terminology_retrieval_preserves_scope(candidate,query):
    result=search_tool(None,{'query':query,'city':'Madrid'},remote=True,shared=False)
    assert result['status']=='only_general_background'
    row=result['passages'][0]
    assert row['id']=='public-it-pums-terminology'
    assert row['language']=='it' and row['source']['sha256']
    assert 'not a verified formal acronym' in row['text']
    assert row['location_scope']=='general_not_city_verified'
    assert 'IAM content' in row['text']


def test_sharing_and_irrelevant_queries_do_not_return_glossary(candidate):
    assert search_tool(None,{'query':'What is PUMS?'},remote=True,shared=True)['passages']==[]
    assert search_tool(None,{'query':'What is the drone project in Madrid?'},remote=True,shared=False)['passages']==[]


@pytest.mark.parametrize('phrase,kind,level',[
 ('Please give me the scale.','scale',None),('What does Level 3 mean?','definition',3),
 ('I would choose Level 5 because I can propose safeguards.','selected',5),
 ('I do not think Level 5 describes me.','rejected',None),('I disagree with Level 5.','rejected',None),
 ('I am somewhere between Level 4 and Level 5.','uncertain',None),('Maybe Level 5, but I am not sure.','uncertain',None),
 ('I selected Level 5 because the scale describes my ability to propose safeguards.','selected',5),
 ('I think 6 would be better','selected',6),('I think 5','selected',5),
 ('I would probably say 7','selected',7),('Why not 6?','other',None),
])
def test_review_intent_respects_negation_uncertainty_and_reasons(phrase,kind,level):
    intent=participant_review_intent(phrase)
    assert intent['kind']==kind
    assert intent.get('level')==level


@pytest.mark.parametrize('phrase',[
 'I do not think Level 5 describes me.','I disagree with Level 5.',
 'I am somewhere between Level 4 and Level 5.','Maybe Level 5, but I am not sure.',
])
def test_review_does_not_assign_a_rejected_or_uncertain_level(phrase):
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    chat.suggestion={'status':'unavailable','level':None};before=deepcopy(chat.suggestion)
    chat._fn_review(phrase)
    assert chat.participant_review['preferred_level'] is None
    assert chat.suggestion==before
    assert not chat.active_evidence()


def test_reason_mentioning_scale_is_saved_once_without_redisclosure():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    chat.suggestion={'status':'unavailable','level':None}
    chat._fn_review('I selected Level 5 because the scale describes my ability to propose safeguards.')
    assert chat.participant_review['preferred_level']==5
    assert chat.participant_review['reason_text']=='the scale describes my ability to propose safeguards.'
    assert chat.stage=='ended' and chat.messages[-1]['act']=='end'
    assert not chat.active_evidence()


@pytest.mark.parametrize('choice,level,confidence',[
    ('I think 6 would be better',6,'stated'),('I think 5',5,'stated'),
    ('I would probably say 7',7,'tentative'),
])
def test_free_form_self_assessment_records_separately(choice,level,confidence):
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    chat.suggestion={'status':'unavailable','level':None}
    chat._fn_review(choice)
    assert chat.participant_review['preferred_level']==level
    assert chat.participant_review['selection_confidence']==confidence
    assert not chat.active_evidence()


def test_why_not_level_is_explanation_request_not_self_assessment():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    chat.suggestion={'status':'suggested','level':5,'explanation':'Stored result explanation.'}
    chat._clarify_result_question=lambda text,score_client=None: setattr(chat,'clarified',text)
    chat._fn_review('Why not 6?')
    assert chat.clarified=='Why not 6?'
    assert chat.participant_review is None and not chat.active_evidence()


@pytest.mark.parametrize('answer', ['no changes','I already chose'])
def test_self_assessment_reason_can_be_skipped_without_recording_admin_text(answer):
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='review_addition';chat.review_step='self_assessment_reason'
    chat.participant_review={'preferred_level':6,'status':'pending_human_review'}
    chat.suggestion={'status':'suggested','level':5}
    chat._fn_review(answer)
    assert chat.stage=='ended' and chat.participant_review_completed
    assert 'reason_text' not in chat.participant_review
    assert chat.participant_review['preferred_level']==6
    assert chat.stop_reason is None


def test_interview_termination_and_review_completion_are_distinct():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen'
    chat.partial=True;chat.finish('respondent_finish_partial');chat.stage='review';chat.review_step='self_assessment'
    chat.suggestion={'status':'unavailable','level':None}
    chat._fn_review('no changes')
    completion=chat.export()['completion']
    assert completion['partial'] is True
    assert completion['interview_termination_reason']=='respondent_finish_partial'
    assert completion['conversation_completion']=='participant_requested_early_termination'
    assert completion['participant_review_completed'] is True
    assert completion['evidence_sufficiency']!='partial'


def test_affirmative_reply_to_offer_to_end_is_recorded_as_participant_early_stop():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen'
    chat._assistant('That is fine. Would you prefer to end the interview here?',act='natural_reply')
    chat._user('yes',True,'answer')
    chat._assistant('Understood. We will end the interview here.',act='natural_reply')
    chat.finish('model_led_conclusion')
    assert chat.partial is True
    assert chat.interview_termination_reason=='respondent_finish_partial'
    assert direct_intent('let’s finish please')=='stop'
    assert direct_intent('lets finish please')=='stop'


def test_methodology_keeps_registered_bank_and_no_stock_disclaimer():
    from iam_sra.fn_interview import methodological_guide, specification
    guide=methodological_guide('citizen','short')
    registered=specification()['topic_suggestions']['citizen_short']
    assert guide['registered_topics']==registered
    assert any('citizens can take part' in item.casefold() for item in registered)
    assert 'without a stock disclaimer' in guide['topic_use']
    from iam_sra.natural_turn import NaturalTurn
    assert set(NaturalTurn.model_fields)=={'reply','action','focus'}
    prompt=open('prompts/fn-interviewer-v2.txt').read().casefold()
    assert 'brief, natural acknowledgement' in prompt
    assert 'without restating the whole answer' in prompt
    assert 'citizen participation remains a valid fn topic' in prompt
    assert 'do not recite a stock disclaimer' in prompt


def test_api_terminology_single_submission_and_protected_input_not_retained(candidate,tmp_path):
    from test_architecture_records import new_service,application,Browser,wait_jobs
    from uuid import uuid4
    service=new_service(tmp_path)
    try:
        browser=Browser(application(service));sid=browser.new({'mode':'chat'})['id']
        chat=service.records[sid].engine;chat.profile='organisational';chat.stage='conversation';chat.objective='remit'
        chat._assistant('What was your unit involved in?',act='natural_reply')
        service.records[sid].view=service.adapter.present(chat,sid,service.records[sid].version)
        for text in ['they were part of our PUMS discussion','do you know what PUMPS is?','do you know what pumps is?']:
            browser.read();version=browser.view['version'];key=str(uuid4())
            first=browser.submit('chat_message',{'text':text},version=version,request_id=key)
            assert first.status_code==202,first.json
            duplicate=browser.submit('chat_message',{'text':text},version=version,request_id=key)
            assert duplicate.status_code in {200,202},duplicate.json
            wait_jobs(service,[first.json['job_id']])
            view=browser.read();assert view['preview'] is None
            assert sum(row['role']=='respondent' and row['text']==text for row in view['chat']['messages'])==1
        protected='Email me at alice@example.org'
        rejected=browser.submit('chat_message',{'text':protected})
        assert rejected.status_code==422 and rejected.json['error']['code']=='privacy_clarification'
        assert browser.read()['preview'] is None
        assert protected not in json.dumps(service.records[sid].engine.messages)
        exported=browser.client.get(f'/v1/sessions/{sid}/export?format=jsonl')
        assert exported.status_code==200
        assert protected not in exported.data.decode() and '[private detail removed]' not in exported.data.decode()
        import sqlite3
        with sqlite3.connect(tmp_path/'interviews.sqlite') as db:
            assert protected not in db.execute('select body from fn_session').fetchone()[0]
    finally:service.close()


@pytest.mark.parametrize('language,text,city,alias',[
 ('it','coinvolgimento dei cittadini','Milan','public engagement'),
 ('es','consulta pública local','Madrid','local consultation'),
 ('pt','acesso aos serviços','Coimbra','access to services'),
])
def test_original_language_and_explicit_aliases_support_bounded_retrieval(candidate,monkeypatch,language,text,city,alias):
    import iam_sra.knowledge_tool as knowledge
    row={'id':'synthetic-local-'+language,'text':text,'search_text':text,'aliases':[alias],
         'city':city,'language':language,'permitted_use':['citizen_explanation'],
         'remote_processing_allowed':True,'data_sharing_allowed':False,'review_status':'synthetic_fixture',
         'source':{'document':'Fictional local plan','sha256':'a'*64,'locator':'synthetic section 1',
                   'version':'fictional-v1','source_status':'fictional_draft','language':language}}
    monkeypatch.setattr(knowledge,'load_shareable_collection',lambda:{'passages':[row]})
    result=search_tool(None,{'query':alias,'city':city},remote=True,shared=False)
    assert result['passages'][0]['text']==text and result['passages'][0]['language']==language
    assert result['passages'][0]['source']['source_status']=='fictional_draft'
    other='Madrid' if city!='Madrid' else 'Coimbra'
    assert search_tool(None,{'query':alias,'city':other},remote=True,shared=False)['passages']==[]
    row['remote_processing_allowed']=False
    assert search_tool(None,{'query':alias,'city':city},remote=True,shared=False)['passages']==[]


def test_local_ingestion_requires_explicit_review_scope_permissions_and_provenance(candidate):
    from pathlib import Path
    data=json.loads(Path('configs/knowledge_terminology.json').read_text())
    assert validate_local_collection(data,strict_metadata=True)
    data['passages'][0].pop('language')
    with pytest.raises(ValueError):validate_local_collection(data,strict_metadata=True)


def test_forward_privacy_restoration_rescreens_and_preserves_history(monkeypatch):
    from iam_sra.api.session_repository import encode,restore
    old=ChatSession(bank(),synthetic=True);old.architecture_v2=True
    old.inference_configuration['interviewer_prompt']='fn-natural-turn-3.2.0'
    old._assistant('What was discussed?',act='natural_reply')
    old._user('Our PUMS discussion.',True,'answer',evidence_status='candidate_unreviewed')
    old.suggestion={'status':'unavailable','level':None,'scoring_outcome':'assessment_unavailable_transport_failure'}
    body=encode(old,generation=0,receipts={},pending=None,preview=None,retry=None)
    before=deepcopy(body)
    monkeypatch.setattr(privacy,'proportionate_candidate_policy',lambda:True)
    monkeypatch.setattr(privacy,'VERSION',privacy.CANDIDATE_VERSION)
    monkeypatch.setattr('iam_sra.chat_session.PRIVACY_VERSION',privacy.CANDIDATE_VERSION)
    new=ChatSession(bank(),synthetic=True);new.architecture_v2=True
    new.inference_configuration['interviewer_prompt']='fn-natural-turn-3.3.0'
    restore(new,body)
    assert new.suggestion==old.suggestion and body==before
    assert all(r.startswith(privacy.CANDIDATE_VERSION+':') for r in new._screening_receipts)
    assert any(e.get('event')=='privacy_policy_transition' for e in new.routing_events)
    recent=encode(new,generation=0,receipts={},pending=None,preview=None,retry=None)
    older=ChatSession(bank(),synthetic=True);older.architecture_v2=True
    older.inference_configuration['interviewer_prompt']='fn-natural-turn-3.2.0'
    with pytest.raises(ValueError):restore(older,recent)


def test_unavailable_evidence_review_is_not_scientific_insufficiency():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='summary'
    chat._assistant('What matters?',act='natural_reply')
    chat._user('Noise matters.',True,'answer',evidence_status='candidate_unreviewed')
    chat._report(score_client=None,append_completion=False)
    assert chat.suggestion['status']=='unavailable'
    assert chat.suggestion['evidence_sufficiency']=='not_judged'
