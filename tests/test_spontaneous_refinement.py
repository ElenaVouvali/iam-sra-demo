"""Offline contracts/failure paths, not a claim of hosted interviewer behaviour."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS
import pytest
from iam_sra.assessment import AssessmentError
from iam_sra.chat_session import ChatSession
from iam_sra.chat_score import validate_profile_match
from iam_sra.fn_interview import methodological_guide, specification, flow_key, topic_guidance_allowed
from iam_sra.inference import UsageBudget, HostedProvider, Generation
from iam_sra.natural_turn import NaturalTurn
from indicator_fixtures import bank


@pytest.mark.parametrize('profile', ['citizen','organisational','technical'])
def test_full_registered_profile_bank_is_context_not_a_question_scheduler(profile):
    guide=methodological_guide(profile)
    assert guide['registered_topics']==specification()['topic_suggestions'][flow_key(profile,'short')]
    assert len(guide['complete_topic_bank_sha256'])==64
    assert set(NaturalTurn.model_json_schema()['properties'])=={'reply','action','focus','context_update'}
    # The model remains free to finish without inventing navigation/coverage.
    assert NaturalTurn(reply='Thank you.',action='finish',focus=None).action=='finish'


def test_additional_source_context_has_separate_hosted_permission(monkeypatch):
    provider=NS(name='openai',usage_mode='synthetic_private')
    guide=methodological_guide('citizen')
    monkeypatch.setenv('IAM_REMOTE_SCORING_SOURCE_SHA256',guide['topic_source'][0]['sha256'])
    monkeypatch.delenv('IAM_REMOTE_TOPIC_GUIDANCE_APPROVED',raising=False)
    assert not topic_guidance_allowed('citizen','short',provider)
    monkeypatch.setenv('IAM_REMOTE_TOPIC_GUIDANCE_APPROVED','1')
    assert topic_guidance_allowed('citizen','short',provider)
    assert methodological_guide('citizen',include_topics=False)['registered_topics']==[]
    provider.usage_mode='complimentary_synthetic'
    assert not topic_guidance_allowed('citizen','short',provider)


def test_exact_shared_window_failure_waits_without_more_http_attempts(tmp_path,monkeypatch):
    import iam_sra.inference as inference
    clock=[1000.0]
    monkeypatch.setattr(inference.time,'time',lambda:clock[0])
    monkeypatch.setattr(inference.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(inference.time,'sleep',lambda delay:clock.__setitem__(0,clock[0]+delay))
    quota=UsageBudget(6,100000,6000000,journal=str(tmp_path/'usage.sqlite'))
    quota.reserve(71800)
    # Same original failing arithmetic: 71800 + 37658 > 100000.
    with pytest.raises(AssessmentError) as error:quota.reserve(37658)
    assert error.value.code=='service_busy'
    monkeypatch.setattr(inference,'screen_generation_request',lambda *a:None)
    provider=HostedProvider('openai','gpt-fixture',NS(),quota)
    calls=[]
    monkeypatch.setattr(provider,'_send',lambda *a:(calls.append(a),Generation('{"ok":true}',1,1))[1])
    # Encode an exact 37658-unit reservation including the framing and output.
    system='x'*37000
    framing=len(json.dumps([system,'',None,(),()],ensure_ascii=False).encode())
    provider.generate(system,'',schema=None,max_tokens=37658-framing,deadline=1120)
    assert len(calls)==1 and clock[0]>=1060
    assert quota.tpm==100000
    import sqlite3
    with sqlite3.connect(tmp_path/'usage.sqlite') as db:
        assert db.execute('select count(*) from reservations').fetchone()[0]==2


def test_validated_result_can_be_revalidated_without_trusting_derived_fields():
    chat=ChatSession(bank(),synthetic=True);chat.profile='citizen'
    payload={'anchors':chat._rubric()['anchors'],'originals':[{'id':'m9','text':'Noise matters to me.'}]}
    raw={'selected_anchor_id':payload['anchors'][0]['id'],'boundary_direction':'higher',
         'citations':[{'evidence_id':'m9'}],'explanation':'You identified a concern.',
         'boundary':'More established capability was not described.',
         'material_conflict':False,'evidence_incomplete':False,'gaps':[]}
    once=validate_profile_match(raw,payload)
    twice=validate_profile_match(once,payload)
    assert twice['citations']==once['citations']
    once['citations'][0]['quote']='An invented statement.'
    with pytest.raises(AssessmentError):validate_profile_match(once,payload)
    raw.update(selected_anchor_id=None,citations=[],boundary=None,boundary_direction=None)
    assert validate_profile_match(validate_profile_match(raw,payload),payload)['selected_anchor_id'] is None


@pytest.mark.parametrize('status',['unavailable','abstained'])
def test_scale_and_independent_self_assessment_without_a_model_result(status):
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='review'
    chat.suggestion={'status':status,'level':None,'scoring_outcome':'assessment_unavailable_rate_limited' if status=='unavailable' else 'scientific_abstention', 'explanation':'No automatic result.'}
    original=deepcopy(chat.suggestion)
    chat._review_prompt()
    assert chat.messages[-1]['act']=='result_review'
    assert chat.stage=='review' and chat.suggestion==original
    assert chat.view()['scale'] is not None
    if status=='unavailable':
        assert chat.review_step=='non_numeric_result'
        assert chat.view()['self_assessment_available'] is False
        assert chat.response_options()==[]
        chat._fn_review('I would choose level 3 because I recognise some concerns.')
        assert chat.stage=='review'
        assert chat.participant_review is None
        assert chat.messages[-1]['act']=='assessment_gap'
        assert chat.messages[-2]['evidence_status']=='interaction_only'
        chat._fn_review('No changes.')
        assert chat.stage=='ended' and chat.participant_review_completed
        assert chat.participant_review['status']=='completed_without_numeric_result'
        assert 'preferred_level' not in chat.participant_review
        assert chat.participant_review['readiness_evidence'] is False
        assert chat.view()['completion']['assessment_status']=='technical_or_permission_failure'
        assert chat.view()['completion']['participant_review_status']=='completed_without_numeric_result'
        commented=ChatSession(bank(),synthetic=True);commented.architecture_v2=True
        commented.profile='citizen';commented.stage='review';commented.review_step='non_numeric_result'
        commented.suggestion=deepcopy(original)
        commented._fn_review('I remain concerned about noise, but I cannot verify a number.')
        assert commented.stage=='ended'
        assert commented.participant_review['status']=='comment_recorded_without_numeric_result'
        assert commented.view()['completion']['participant_review_status']=='comment_recorded_without_numeric_result'
        assert commented.participant_review['readiness_evidence'] is False
        return
    assert chat.review_step=='insufficient_continuation'
    for request in ['Show me the scale.','Please give me the scale.','Ok please give me the scale.','What is level 3?','Can I choose my own level?','Why was no score produced?']:
        chat._fn_review(request,object()) # object has no GPT methods; requests must be local.
        assert chat.messages[-2]['evidence_status']=='interaction_only'
        assert chat.suggestion==original
    chat._fn_review('I would choose level 3 because I recognise some concerns.')
    assert chat.participant_review['preferred_level']==3
    assert not chat.participant_review['independent_validation']
    assert chat.participant_review['choice']=='participant_self_assessment'
    assert chat.stage=='ended'
    assert chat.participant_review['reason_text']=='I recognise some concerns.'
    assert chat.participant_review['reason_is_readiness_evidence'] is False
    assert chat.suggestion==original


def test_scoring_only_failure_retains_review_and_original_failed_result():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen';chat.stage='summary'
    chat._assistant('What matters to you?',act='natural_reply')
    answer=chat._user('Noise matters to me.',True,'answer',evidence_status='candidate_unreviewed')
    admin=chat._user('What does the service mean?',True,'answer',evidence_status='candidate_unreviewed')
    class Scorer:
        last_metrics={'generation_calls':1};last_settings={};last_diagnostics=[];last_score_diagnostics={}
        review_calls=0
        failing=True
        def review_transcript(self,payload):
            self.review_calls+=1
            return {'messages':[{'evidence_id':answer['id'],'disposition':'testimony','modes':['reported'],'origins':['spontaneous']},{'evidence_id':admin['id'],'disposition':'interaction_only','modes':[],'origins':[]}],'scope':[]}
        def match_profile(self,payload):
            if self.failing:raise AssessmentError('rolling limit',code='service_busy')
            return {'selected_anchor_id':None,'boundary_direction':None,'citations':[],
                'explanation':'The original answer identifies a concern; the reviewed evidence does not settle a defensible overall judgment.',
                'boundary':None,'material_conflict':False,'evidence_incomplete':True,'gaps':[]}
    scorer=Scorer();chat._report(score_client=scorer,append_completion=False)
    assert chat.suggestion['status']=='unavailable'
    assert chat.suggestion['evidence_sufficiency']=='not_judged'
    assert chat.suggestion['scoring_outcome']=='assessment_unavailable_rate_limited'
    failed=deepcopy(chat.suggestion)
    originals=deepcopy(chat.active_evidence())
    scorer.failing=False
    chat.retry_assessment(score_client=scorer)
    assert scorer.review_calls==1
    assert chat.suggestion['status']=='abstained'
    assert chat.initial_results[-1]['suggestion']==failed
    assert chat.active_evidence()==originals


def test_topic_prompt_observations_do_not_become_information_or_readiness_evidence():
    from iam_sra.assessment_evidence import review_transcript
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True;chat.profile='citizen'
    prompt=chat._assistant('We could also consider noise. What would matter to you?',act='natural_reply')
    answer=chat._user('Noise matters because night-time deliveries could disturb sleep; I would ask for quiet hours.',True,'answer',evidence_status='candidate_unreviewed')
    noise=methodological_guide('citizen')['registered_topics'].index('noise')
    class Reviewer:
        last_metrics={}
        def review_transcript(self,payload):
            return {'messages':[{'evidence_id':answer['id'],'disposition':'testimony','modes':['hypothetical_or_normative'],'origins':['prompted_elaboration']}],'scope':[],
                'topic_prompts':[{'message_id':prompt['id'],'topic_indices':[noise]},
                                 {'message_id':answer['id'],'topic_indices':[noise]}]}
    review_transcript(Reviewer(),chat)
    observed=chat.assessment_evidence_review['topic_exposures']
    assert len(observed)==1 and observed[0]['message_id']==prompt['id']
    assert observed[0]['topic_references'][0]['label']=='noise'
    assert observed[0]['newly_supplied_information'] is False
    assert observed[0]['readiness_evidence'] is False
    assert chat.active_evidence()[0]['text']==answer['text']
    assert chat.assessment_evidence_review['messages'][0]['origins']==['prompted_elaboration']
    assert chat.exposures==[] # No factual-information exposure was invented.


def test_oversized_request_is_capacity_failure_not_an_unbounded_rate_retry(monkeypatch):
    import iam_sra.inference as inference
    monkeypatch.setattr(inference,'screen_generation_request',lambda *a:None)
    provider=HostedProvider('openai','gpt-fixture',NS(),UsageBudget(6,1000,6000000))
    with pytest.raises(AssessmentError) as error:
        provider.generate('x'*2000,'',schema=None,max_tokens=50,deadline=__import__('time').monotonic()+2)
    assert error.value.code=='budget' and error.value.field=='request_size'


def test_rate_wait_ends_at_existing_deadline_without_a_provider_call(monkeypatch):
    import iam_sra.inference as inference
    clock=[1000.0]
    monkeypatch.setattr(inference.time,'time',lambda:clock[0])
    monkeypatch.setattr(inference.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(inference.time,'sleep',lambda delay:clock.__setitem__(0,clock[0]+delay))
    monkeypatch.setattr(inference,'screen_generation_request',lambda *a:None)
    quota=UsageBudget(1,100000,6000000);quota.reserve(1)
    provider=HostedProvider('openai','gpt-fixture',NS(),quota)
    with pytest.raises(AssessmentError) as error:
        provider.generate('Safe test.','',schema=None,max_tokens=50,deadline=1003)
    assert error.value.code=='service_busy'
    assert clock[0]<=1003 and quota.calls==1
