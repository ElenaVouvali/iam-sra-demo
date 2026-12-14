"""Actual client/HTTP/validation/controller path with labelled synthetic outputs.

These tests establish integration behaviour, not real Qwen semantic accuracy.
The smoke runner separately exercises pinned Qwen inference and real privacy.
"""
import json

import httpx
import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.chat_client import ChatClient, FNReply
from iam_sra.chat_session import ChatSession
from indicator_fixtures import bank
from fn_fixture import reply, SyntheticInterpreter


DEFINITION='An aircraft that can fly without a pilot sitting inside it.'
USES='Photography, deliveries and maybe emergency services.'


def opening():
    session=ChatSession(bank(),synthetic=True)
    for text in ('A','Madrid','yes'):session.send(text,SyntheticInterpreter())
    assert session.objective=='drone_description'
    return session


def install_http(monkeypatch, response):
    original=httpx.Client
    calls=[]
    def endpoint(request):
        body=json.loads(request.content)
        calls.append((request.url.path,body))
        if request.url.path=='/tokenize':return httpx.Response(200,json={'count':1200})
        payload=json.loads(body['messages'][-1]['content'])
        generated=response(payload,len([path for path,_ in calls if path=='/v1/chat/completions']))
        content=generated if isinstance(generated,str) else json.dumps(generated)
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':content}}]})
    monkeypatch.setattr(httpx,'Client',lambda **kw:original(transport=httpx.MockTransport(endpoint),**kw))
    return calls


@pytest.mark.parametrize('wording', ['Thank you.', 'In your own words, what is a drone?',
    'How do you feel about your privacy?', '', None, 'Unneeded text. '*70])
def test_clear_fn_answers_advance_once_despite_unused_wording(monkeypatch,wording):
    def output(payload,_):
        value=reply(payload)
        value['message']=wording
        return value
    calls=install_http(monkeypatch,output)
    s=opening();client=ChatClient()
    for text,goal,next_goal in ((DEFINITION,'drone_description','drone_uses'),
                                (USES,'drone_uses','healthcare_awareness')):
        s.send(text,client)
        assert s.fn.coverage[goal]['status']=='explored'
        assert s.fn.coverage[goal]['evidence_ids']==[s.active_evidence()[-1]['id']]
        assert s.objective==next_goal and not s.failed_turn_id and not s.failures
        assert s.messages[-1]['act']=='question'
    assert len([path for path,_ in calls if path=='/v1/chat/completions'])==2
    assert all(metric['generation_calls']==1 for metric in s.metrics)
    assert s.view()['answer_processing']['status']=='ready'


def test_compact_fn_schema_keeps_grounding_and_omits_legacy_annotation_work():
    properties=FNReply.model_json_schema()['properties']
    assert set(properties)=={'interpretation','message','context_facts','source_ids','decision_summary'}
    assert FNReply.model_json_schema()['required']==['interpretation']


@pytest.mark.parametrize('comparison',[False,True])
def test_empty_answer_wording_tasks_do_not_require_invented_interpretation(monkeypatch,comparison):
    def output(payload,_):
        result={'message':'Can you explain what the word drone means to you?'}
        if comparison:
            result.update(proposed_action='offer_comparison',variants=[
                'Can you describe a drone in everyday language?',
                'What does the word drone mean to you?'])
        return result
    install_http(monkeypatch,output)
    s=opening();request=s._request('',comparison=comparison)
    result=ChatClient().turn(request)
    assert result['interpretation'] is None and not result['_quality_issues']
    if comparison:assert len(result['variants'])==2


def test_omitted_optional_wording_is_accepted_without_a_second_generation(monkeypatch):
    def output(payload,_):
        result=reply(payload);result.pop('message')
        return result
    calls=install_http(monkeypatch,output)
    s=opening();s.send(DEFINITION,ChatClient())
    assert s.objective=='drone_uses' and not s.failures
    assert len([path for path,_ in calls if path=='/v1/chat/completions'])==1


def test_guided_contract_constrains_controller_goals_and_active_evidence_ids(monkeypatch):
    calls=install_http(monkeypatch,lambda payload,_:reply(payload))
    s=opening();s.send(DEFINITION,ChatClient())
    body=next(body for path,body in calls if path=='/v1/chat/completions')
    payload=json.loads(body['messages'][-1]['content'])
    properties=body['guided_json']['$defs']['GoalEvidence']['properties']
    assert set(properties['goal']['enum'])==set(payload['fn']['allowed_objectives'])
    assert payload['current_answer_id'] in properties['evidence_id']['enum']
    assert 'm9999' not in properties['evidence_id']['enum']


@pytest.mark.parametrize('kind',['yes','no','partial'])
def test_current_goal_inherits_answer_disposition_instead_of_default_substantive(kind):
    from iam_sra.chat_client import validate_reply
    s=opening();req=s._request('A qualified fictional response.');req['current_answer_id']='m99'
    out=reply(req,kind=kind);out['interpretation']['coverage'][0].pop('answer_kind')
    value=validate_reply(out,req)
    assert value['interpretation']['coverage'][0]['answer_kind']==kind


def test_information_request_span_resolves_only_exact_screened_answer_and_bad_span_is_optional():
    from iam_sra.chat_client import validate_reply
    s=opening();answer='I do not know the process. Could you explain?'
    req=s._request(answer);needle='Could you explain?';start=answer.index(needle)
    value=reply(req)
    value['interpretation']['information_request']='clarify_current_question'
    value['interpretation']['information_request_span']=[start,start+len(needle)]
    checked=validate_reply(value,req)
    assert checked['interpretation']['information_request_quote']==needle
    bad=reply(req)
    bad['interpretation']['information_request']='clarify_current_question'
    bad['interpretation']['information_request_span']=[-1,999]
    rejected=validate_reply(bad,req)
    assert rejected['interpretation']['information_request'] is None
    assert rejected['interpretation']['answer_quote']==answer
    assert 'interpretation.information_request' in rejected['_annotation_warnings']


def test_irrelevant_optional_topic_quote_cannot_invalidate_clear_definition(monkeypatch):
    def output(payload,_):
        out=reply(payload)
        out['interpretation']['topic_intent']='suggestions'
        out['interpretation']['topic_intent_quote']='An irrelevant optional topic annotation. '*20
        return out
    install_http(monkeypatch,output)
    s=opening();s.send(DEFINITION,ChatClient())
    assert s.objective=='drone_uses' and not s.failures


def test_topic_label_cannot_add_an_unsupported_affected_group_or_impact():
    from iam_sra.chat_client import validate_reply
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short';s.stage='conversation';s.objective='open_priorities'
    request=s._request('Bird nesting seasons and quiet areas are the main things I would want checked.')
    exact=reply(request,topics=[])
    exact['interpretation']['topics']=[{'topic':'Bird nesting seasons','quote':request['answer'],'matches_topic':None}]
    valid=validate_reply(exact,request)
    assert valid['interpretation']['topics'][0]['topic']=='Bird nesting seasons'
    wrong=reply(request,topics=[])
    wrong['interpretation']['topics']=[{'topic':'noise impact on residential areas','quote':request['answer'],'matches_topic':None}]
    rejected=validate_reply(wrong,request)
    assert rejected['interpretation']['topics']==[]
    assert 'interpretation.topics' in rejected['_annotation_warnings']

    land_request=s._request('Maybe where they fly and where they land.')
    land=reply(land_request,topics=[])
    land['interpretation']['topics']=[{'topic':'landing','quote':land_request['answer'],'matches_topic':None}]
    assert validate_reply(land,land_request)['interpretation']['topics'][0]['topic']=='landing'


def test_priority_advance_retries_missing_topics_and_retains_actual_selection(monkeypatch):
    calls=install_http(monkeypatch,lambda payload,attempt:reply(payload,topics=[] if attempt==1 else ['noise']))
    s=opening();s._ask_fn(s.fn.current('citizen','short','priorities'))
    s.send('Noise is the issue I want to focus on.',ChatClient())
    assert [p['topic'] for p in s.priorities]==['noise'] and not s.failures
    assert len([p for p,_ in calls if p=='/v1/chat/completions'])==2


def test_explicit_priorities_recover_from_exact_answer_and_known_concerns_without_repeat(monkeypatch):
    calls=install_http(monkeypatch,lambda payload,attempt:reply(payload,topics=['accountability']))
    s=opening()
    s.concerns=[
        {'topic':'noise near homes','kind':'emerging_topic','evidence_ids':['m88'],
         'spontaneously_raised':True,'suggested_by_interviewer':False,
         'selected_priority':False,'explored':False,'priority':False,
         'indicator_ids':[],'mapping_status':'not_mapped','interpretation_status':'unreviewed',
         'topic_type':'concern'},
        {'topic':'accountability','kind':'emerging_topic','evidence_ids':['m89'],
         'spontaneously_raised':True,'suggested_by_interviewer':False,
         'selected_priority':False,'explored':False,'priority':False,
         'indicator_ids':[],'mapping_status':'not_mapped','interpretation_status':'unreviewed',
         'topic_type':'concern'},
    ]
    s._ask_fn(s.fn.current('citizen','short','priorities'))
    s.send('Noise and accountability are my main priorities.',ChatClient())
    assert {p['topic'] for p in s.priorities}=={'noise near homes','accountability'}
    assert len([p for p,_ in calls if p=='/v1/chat/completions'])==1
    assert s.objective!='priorities' or s.messages[-1]['text']!='To make sure I understood your choice, which issue or issues would you like us to focus on first? You can choose one, a few, or say you do not want to select any.'


def test_priority_advance_cannot_silently_drop_one_rejected_topic(monkeypatch):
    def output(payload,attempt):
        wrong=next(goal for goal in payload['fn']['allowed_objectives'] if '_' in goal)
        return reply(payload,topics=[wrong,'wildlife'] if attempt==1 else ['noise','wildlife'])
    calls=install_http(monkeypatch,output)
    s=opening();s._ask_fn(s.fn.current('citizen','short','priorities'))
    s.send('Noise and wildlife matter most to me.',ChatClient())
    assert {p['topic'] for p in s.priorities}=={'noise','wildlife'} and not s.failures
    assert len([p for p,_ in calls if p=='/v1/chat/completions'])==2


@pytest.mark.parametrize('fault',['evidence_id','goal','missing_interpretation'])
def test_bad_grounding_is_retried_and_cannot_become_coverage(monkeypatch,fault):
    def output(payload,attempt):
        result=reply(payload)
        if attempt==1:
            if fault=='quote':result['interpretation']['answer_quote']='An invented quotation.'
            if fault=='evidence_id':result['interpretation']['coverage'][0]['evidence_id']='m9999'
            if fault=='goal':result['interpretation']['coverage'][0]['goal']='qualification_evidence'
            if fault=='missing_interpretation':result.pop('interpretation')
        return result
    calls=install_http(monkeypatch,output)
    s=opening();s.send(DEFINITION,ChatClient())
    assert s.objective=='drone_uses' and not s.failures
    assert len([path for path,_ in calls if path=='/v1/chat/completions'])==2
    assert s.fn.coverage['drone_description']['evidence_ids']==[s.active_evidence()[-1]['id']]
    assert 'm9999' not in s.fn.coverage['drone_description']['evidence_ids']


def test_real_semantic_ambiguity_still_receives_one_relevant_followup(monkeypatch):
    def output(payload,_):
        result=reply(payload,coverage=[],action='clarify')
        result['message']='What do you mean by machine here?'
        return result
    install_http(monkeypatch,output)
    s=opening();s.send('It is a machine, but I am unsure which kind.',ChatClient())
    assert s.objective=='drone_description' and not s.failed_turn_id
    assert s.messages[-1]['text']=='What do you mean by machine here?'
    assert 'drone_description' not in s.fn.coverage


@pytest.mark.parametrize('kind,status',[('uncertain','unknown'),('declined','declined')])
def test_explicit_uncertainty_or_refusal_cannot_be_overridden_by_explored_annotation(monkeypatch,kind,status):
    def output(payload,_):
        result=reply(payload,kind=kind,status='explored')
        result['interpretation']['coverage'][0]['answer_kind']='substantive'
        return result
    install_http(monkeypatch,output)
    answer = (
        'I prefer not to answer.'
        if kind == 'declined'
        else 'I do not know how to describe it.'
    )
    s=opening();s.send(answer,ChatClient())
    assert s.fn.coverage['drone_description']['status']==status
    assert s.fn.facts['drone_description']==kind
    assert s.objective=='drone_uses'
    assert s.annotations[-1]['answer_kind']==kind
    assert s.suggestion is None


def test_negative_examples_answer_records_no_knowledge_claim_or_numeric_readiness(monkeypatch):
    install_http(monkeypatch,lambda payload,_:reply(payload,
        kind='uncertain' if payload['fn']['evidence_goal']=='drone_description' else 'no',
        status='unknown' if payload['fn']['evidence_goal']=='drone_description' else 'explored'))
    s=opening();s.send('I do not know how to describe it.',ChatClient())
    s.send("I can't think of any examples.",ChatClient())
    assert s.fn.coverage['drone_uses']['status']=='explored' and s.fn.facts['drone_uses']=='no'
    assert s.annotations[-1]['goal_evidence'][0]['answer_kind']=='no'
    assert s.objective=='drone_explanation' and not s.concerns and s.suggestion is None
    s.send('yes',ChatClient())
    assert s.objective=='healthcare_awareness'
    assert s.fn.coverage['drone_description']['status']=='unknown'
    assert sum(e['kind']=='FN_explanation' for e in s.exposures)==1


@pytest.mark.parametrize('answer,polarity,next_goal', [
    ('Yes. I attended a simulation where different routes were compared.', 'yes', 'demonstration_view'),
    ('No, I have never attended a demonstration.', 'no', 'hypothetical_comparison'),
    ('I may have seen something, but I am not sure.', 'uncertain', 'hypothetical_comparison'),
    ('I attended a simulation, but it did not help me decide.', 'yes', 'demonstration_view'),
])
def test_demonstration_polarity_is_separate_from_evidence_richness(monkeypatch,answer,polarity,next_goal):
    def output(payload,_):
        result=reply(payload,kind='substantive',status='explored')
        result['interpretation']['answer_polarity']=polarity
        return result
    install_http(monkeypatch,output)
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    nodes=s.fn.nodes('citizen','short');target=next(i for i,n in enumerate(nodes) if n['id']=='demonstration')
    for node in nodes[:target]:s.fn.record(node['id'],None,'not_applicable')
    s.stage='conversation'
    s._ask_fn(s.fn.current('citizen','short','demonstration'))
    s._fn_turn(answer,ChatClient())
    assert s.fn.coverage['demonstration']['status']=='explored'
    assert s.fn.facts['demonstration']==polarity
    assert s.fn.facts['demonstration_evidence_kind']=='substantive'
    assert s.objective==next_goal


def test_uncertain_local_operation_does_not_become_verified_or_force_local_basis(monkeypatch):
    def output(payload,_):
        result=reply(payload,kind='uncertain',status='unknown')
        result['interpretation']['answer_polarity']='uncertain'
        return result
    install_http(monkeypatch,output)
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    nodes=s.fn.nodes('citizen','short');target=next(i for i,n in enumerate(nodes) if n['id']=='local_awareness')
    for node in nodes[:target]:s.fn.record(node['id'],None,'not_applicable')
    s.stage='conversation'
    s._ask_fn(s.fn.current('citizen','short','local_awareness'))
    s._fn_turn("I don't know whether there have been local tests.",ChatClient())
    assert s.fn.coverage['local_awareness']['status']=='unknown'
    assert s.fn.coverage.get('local_basis') is None
    assert s.objective=='open_priorities'


def test_tentative_local_testing_preserves_uncertainty_and_asks_source_followup(monkeypatch):
    def output(payload,_):
        result=reply(payload,kind='uncertain',status='unknown')
        result['interpretation']['answer_polarity']='uncertain'
        return result
    install_http(monkeypatch,output)
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    nodes=s.fn.nodes('citizen','short');target=next(i for i,n in enumerate(nodes) if n['id']=='local_awareness')
    for node in nodes[:target]:s.fn.record(node['id'],None,'not_applicable')
    s.stage='conversation';s._ask_fn(s.fn.current('citizen','short','local_awareness'))
    s._fn_turn("I think there have been tests, but I'm not sure.",ChatClient())
    assert s.fn.facts['local_awareness']=='partial'
    assert s.fn.coverage['local_awareness']['status']=='explored'
    assert s.objective=='local_basis'
    assert s.context['city_status']=='not_established'
    assert s.annotations[-1]['answer_kind']=='partial'


@pytest.mark.parametrize('answer,expected', [
    ('I think there have been tests, but I am not sure.',True),
    ('I do not know whether there have been local tests.',False),
    ('I think no tests have happened here.',False),
    ('I heard about an operation, but it was in another city.',False),
])
def test_tentative_local_basis_detection_never_asserts_operation(answer,expected):
    from iam_sra.fn_interview import tentative_local_operation_report
    assert tentative_local_operation_report(answer) is expected


@pytest.mark.parametrize('answer,expected', [
    ("No, I don't know.",'uncertain'),
    ("I don't know exactly; I think it might be used for urgent deliveries.",'partial'),
    ('No, that service is not offered here.','not_uncertain'),
])
def test_explicit_answer_uncertainty_is_not_flattened(answer,expected):
    from iam_sra.fn_interview import explicit_answer_uncertainty
    assert explicit_answer_uncertainty(answer)==(None if expected=='not_uncertain' else expected)


def test_correction_of_initial_no_invalidates_conditional_demonstration_route(monkeypatch):
    def output(payload,_):
        result=reply(payload,kind='substantive',status='explored')
        result['interpretation']['answer_polarity']='no'
        return result
    install_http(monkeypatch,output)
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    nodes=s.fn.nodes('citizen','short');target=next(i for i,n in enumerate(nodes) if n['id']=='demonstration')
    for node in nodes[:target]:s.fn.record(node['id'],None,'not_applicable')
    s.stage='conversation';s._ask_fn(s.fn.current('citizen','short','demonstration'))
    s._fn_turn('No, I have never attended one.',ChatClient())
    assert s.objective=='hypothetical_comparison'
    s.send('back',ChatClient())
    assert s.pending_correction
    s.send('Correction: I did attend a route simulation.',ChatClient())
    assert 'demonstration' not in s.fn.coverage
    assert s.objective=='demonstration'


def test_review_prompt_explains_validated_result_before_validation_choices():
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short';s.stage='review'
    s.architecture_v2=True
    s.suggestion={'status':'suggested','level':6,'anchor_id':'citizen_short-6',
        'anchor':{'level':6,'label':'Informed evaluation'},
        'explanation':'Your answers compare evidence and options.',
        'citations':[{'evidence_id':'m12','quote':'I would compare route times.'}],
        'boundary':'Influence needs evidence that a decision changed.'}
    s._review_prompt()
    result=next(row['text'] for row in s.messages if row.get('act')=='result_review')
    scale=s.messages[-1]
    assert 'Provisional result · CRL 6 — Informed evaluation' in result
    assert 'Please read the full scale below' in result
    assert 'I would compare route times.' not in result
    assert 'Influence needs evidence that a decision changed.' in result
    assert scale['act']=='self_assessment_scale'
    assert len(scale['scale']['anchors'])==9


def test_abstention_review_uses_specific_available_evidence_gap():
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short';s.stage='review'
    s.suggestion={'status':'abstained','level':None,
        'explanation':'The account does not establish whether feedback changed a decision.',
        'gaps':['Feedback outcome remains uncertain.']}
    s._review_prompt()
    assert 'does not establish whether feedback changed a decision' in s.messages[-1]['text']
    assert 'Feedback outcome remains uncertain.' in s.messages[-1]['text']


def test_participant_score_text_hides_internal_anchor_identifiers():
    from iam_sra.chat_session import participant_score_text
    text=participant_score_text('Evidence fits Awareness (citizen_short-2, evidence-4), not citizen_extended-3.')
    assert 'citizen_short-2' not in text and 'citizen_extended-3' not in text
    assert 'evidence-4' not in text
    assert participant_score_text("This meets technical-4's requirement.")=='This meets requirement.'


def test_scoring_context_marks_hypothetical_objectives_without_copying_questions():
    from iam_sra.chat_session import score_evidence_mode
    assert score_evidence_mode('problem_action')=='hypothetical_or_normative'
    assert score_evidence_mode('participation_capability')=='hypothetical_or_normative'
    assert score_evidence_mode('feedback_outcome')=='reported_experience_or_prior_knowledge'
    assert score_evidence_mode('open_priorities')=='open_or_other'


def test_scoring_validation_failure_preserves_original_proposal_and_explains_gap():
    from iam_sra.assessment import AssessmentError
    class InvalidScore:
        last_score_diagnostics={'model_proposed_anchor':True,'model_proposed_anchor_id':'citizen_short-7',
            'model_proposed_alternative_anchor_id':None,'material_conflict':False,
            'evidence_incomplete':False,'validator_suppressed_proposal':False}
        last_metrics={'generation_calls':2,'generated_tokens':400,'reasoning_characters':1000,
                      'generation_http_seconds':20,'model_wait_seconds':0}
        last_settings={'enable_thinking':True}
        last_diagnostics=[]
        def match_profile(self,payload):
            raise AssessmentError('Invalid boundary.',code='evidence',field='boundary')
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    s._user('I do not know whether feedback changed a decision.',True,'answer')
    s._report(score_client=InvalidScore())
    assert s._last_decision['score_flag_diagnostics']['model_proposed_anchor_id']=='citizen_short-7'
    assert s.suggestion['status']=='unavailable' and s.suggestion['level'] is None
    assert 'model_estimate' not in s.suggestion
    assert s.suggestion['considered_evidence_ids']==[s.messages[2]['id']]
    review=s.messages[-1]['text']
    assert 'valid comparison with a neighboring level' in review
    assert 'valid provisional profile judgment is unavailable' not in review


def test_boundary_only_failure_shows_registered_model_suggestion_with_active_exact_evidence():
    from iam_sra.assessment import AssessmentError
    class BoundaryOnlyFailure:
        last_metrics={'generation_calls':2,'generated_tokens':400,'reasoning_characters':1000,
                      'generation_http_seconds':20,'model_wait_seconds':0}
        last_settings={'enable_thinking':True}
        last_diagnostics=[]
        def match_profile(self,payload):
            row=payload['originals'][0]
            self.last_score_diagnostics={
                'model_proposed_anchor':True,'model_proposed_anchor_id':'citizen_short-5',
                'model_proposed_alternative_anchor_id':'invented-anchor',
                'model_proposed_citations':[{'evidence_id':row['id'],'quote':None}],
                'material_conflict':False,'evidence_incomplete':False,
                'consistency_check':'consistent'}
            raise AssessmentError('Invalid adjacent boundary.',code='evidence',field='alternative_anchor_id')
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    row=s._user('I would require quiet hours and public impact evidence.',True,'answer')
    s._report(score_client=BoundaryOnlyFailure())
    estimate=s.suggestion['model_estimate']
    assert s.suggestion['status']=='unavailable' and s.suggestion['level'] is None
    assert estimate['status']=='unvalidated_model_suggestion'
    assert estimate['profile_code']=='CRL' and estimate['level']==5
    assert estimate['anchor_label']=='Co-design'
    assert estimate['citations']==[{'evidence_id':row['id'],'quote':row['text']}]
    text=next(item['text'] for item in s.messages if item.get('act')=='assessment_gap')
    assert 'Unvalidated model estimate: CRL 5 — Co-design' in text
    assert 'not a validated readiness result' in text
    assert row['text'] not in text
    assert s.export()['suggestion']['model_estimate']==estimate


def test_scoring_failure_runs_bounded_best_fit_and_displays_only_registered_anchor_with_exact_answer():
    from iam_sra.assessment import AssessmentError
    class RecoverableScoreFailure:
        last_score_diagnostics={}
        last_metrics={'generation_calls':1,'generated_tokens':80,'reasoning_characters':20,
                      'generation_http_seconds':2,'model_wait_seconds':0}
        last_settings={'enable_thinking':True}
        last_diagnostics=[]
        def match_profile(self,payload):
            raise AssessmentError('Scoring output was truncated.',code='schema',field='response')
        def estimate_profile(self,payload):
            row=payload['originals'][0]
            self.last_metrics={'generation_calls':1,'generated_tokens':35}
            self.last_estimate_diagnostics={'anchor_id':'citizen_short-5','evidence_ids':[row['id']]}
            return {'anchor_id':'citizen_short-5','anchor_label':'Co-design','level':5,
                    'citations':[{'evidence_id':row['id'],'quote':'model text is ignored'}]}
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    row=s._user('I would ask for quiet evening flights and published noise results.',True,'answer')
    s._report(score_client=RecoverableScoreFailure())
    estimate=s.suggestion['model_estimate']
    assert s.suggestion['status']=='unavailable' and s.suggestion['level'] is None
    assert s.suggestion['scoring_outcome']=='unvalidated_best_fit_estimate'
    assert estimate['status']=='unvalidated_model_suggestion'
    assert estimate['level']==5 and estimate['anchor_id']=='citizen_short-5'
    assert estimate['citations']==[{'evidence_id':row['id'],'quote':row['text']}]
    assert 'not passed the full evidence' in estimate['reason']
    assert s.messages[-1]['act']=='self_assessment_scale'
    assert any(item.get('act')=='assessment_gap' and 'Unvalidated model estimate: CRL 5 — Co-design' in item['text']
               for item in s.messages)


def test_scope_insufficient_can_show_only_an_explicitly_unvalidated_estimate():
    class ScopeLimitedScore:
        last_metrics={'generation_calls':1,'generated_tokens':35}
        last_settings={'enable_thinking':True}
        def estimate_profile(self,payload):
            row=payload['originals'][0]
            return {'anchor_id':'organisational-4','anchor_label':'Planning','level':4,
                    'citations':[{'evidence_id':row['id']}]}
    s=ChatSession(bank(),synthetic=True);s.profile='organisational';s.depth='short'
    s.context['organisation_or_unit']=''
    row=s._user('We have discussed a possible pilot, but no plan has been approved.',True,'answer')
    s._report(score_client=ScopeLimitedScore())
    estimate=s.suggestion['model_estimate']
    assert s.suggestion['status']=='abstained' and s.suggestion['level'] is None
    assert estimate['level']==4 and estimate['anchor_id']=='organisational-4'
    assert 'scope limitation' in estimate['reason']
    assert estimate['citations']==[{'evidence_id':row['id'],'quote':row['text']}]


def test_no_respondent_evidence_never_gets_a_fallback_number():
    class MustNotEstimate:
        def estimate_profile(self,payload):raise AssertionError('No evidence means no model estimate call')
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    s._report(score_client=MustNotEstimate())
    assert 'model_estimate' not in s.suggestion
    assert s.suggestion['level'] is None


def test_score_client_fallback_resolves_only_registered_anchor_and_active_evidence(monkeypatch):
    from iam_sra.chat_score import ChatScoreClient
    payload={'profile':'citizen','scope':{},
        'anchors':[{'id':'citizen_short-1','level':1,'label':'Recognition'},
                   {'id':'citizen_short-2','level':2,'label':'Awareness'}],
        'originals':[{'id':'m3','text':'I would need clear information before deciding.',
                      'objective':'open_priorities','evidence_mode':'open_or_other'}]}
    client=ChatScoreClient()
    monkeypatch.setenv('IAM_MODEL_THINKING','0')
    def request(http_client,stage,system,user,schema,validator,retry_hint=None):
        assert stage=='chat_profile_estimate'
        schema_text=json.dumps(schema)
        assert 'citizen_short-1' in schema_text and 'citizen_short-2' in schema_text
        assert 'evidence-1' in schema_text
        assert user['originals'][0]['text']==payload['originals'][0]['text']
        return validator({'selected_anchor_id':'citizen_short-2','evidence_ids':['evidence-1']})
    monkeypatch.setattr(client,'_request',request)
    result=client.estimate_profile(payload)
    assert result=={'anchor_id':'citizen_short-2','anchor_label':'Awareness','level':2,
        'citations':[{'evidence_id':'m3','quote':payload['originals'][0]['text']}]}


def test_model_estimate_shows_number_without_quotes_and_collects_agreement_reason_separately():
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short';s.stage='review'
    s.suggestion={'status':'abstained','level':None,'model_estimate':{
        'status':'unvalidated_model_suggestion','profile_code':'CRL','level':5,
        'anchor_id':'citizen_short-5','anchor_label':'Co-design','reason':'internal-only reason',
        'citations':[{'evidence_id':'m3','quote':'private passage not for the reviewer'}]}}
    s._review_prompt()
    text=next(item['text'] for item in s.messages if item.get('act')=='assessment_gap')
    assert 'Unvalidated model estimate: CRL 5 — Co-design' in text
    assert 'not a validated readiness result' in text
    assert 'private passage' not in text
    assert 'internal-only reason' not in text
    assert len(s.messages[-1]['scale']['anchors'])==9
    s._fn_review('4')
    assert s.stage=='review_addition' and s.review_step=='self_assessment_reason'
    assert 'why' in s.messages[-1]['text'].casefold()
    evidence_before=[row['id'] for row in s.active_evidence()]
    s._fn_review('I think the estimate is too high because I have never had a way to influence a route decision.')
    assert s.stage=='ended'
    assert s.participant_review['validation']=='respondent_disagrees_with_estimate'
    assert s.participant_review['reason_is_readiness_evidence'] is False
    assert s.participant_review['reason_text'].startswith('I think the estimate is too high')
    assert [row['id'] for row in s.active_evidence()]==evidence_before
    assert s.suggestion['model_estimate']['level']==5


def test_unvalidated_score_fallback_requires_registered_anchor_and_only_active_citations():
    s=ChatSession(bank(),synthetic=True);s.profile='citizen';s.depth='short'
    row=s._user('I would like quieter evening flights.',True,'answer')
    scale=s._rubric()
    originals=[{'id':row['id'],'text':row['text']}]
    diagnostics={'model_proposed_anchor_id':'citizen_short-5',
        'model_proposed_citations':[{'evidence_id':row['id']}],
        'material_conflict':False,'evidence_incomplete':False,'consistency_check':'consistent'}
    assert s._unvalidated_model_estimate(diagnostics,scale,originals,'transport') is None
    diagnostics['model_proposed_citations']=[{'evidence_id':'fabricated-id'}]
    assert s._unvalidated_model_estimate(diagnostics,scale,originals,'boundary') is None
    diagnostics['model_proposed_citations']=[{'evidence_id':row['id']}]
    diagnostics['evidence_incomplete']=True
    estimate=s._unvalidated_model_estimate(diagnostics,scale,originals,'citations')
    assert estimate and 'evidence as incomplete' in estimate['reason']
    diagnostics['evidence_incomplete']=False
    diagnostics['model_proposed_anchor_id']='not-registered'
    assert s._unvalidated_model_estimate(diagnostics,scale,originals,'boundary') is None


def test_model_goal_identifiers_do_not_become_participant_topics_and_wildlife_is_retained(monkeypatch):
    install_http(monkeypatch,lambda payload,_:reply(payload,kind='uncertain',status='unknown',
        topics=['drone_recognition','wildlife']))
    s=opening();s.send('I cannot define it, but I worry about wildlife.',ChatClient())
    assert [row['topic'] for row in s.concerns]==['wildlife']
    assert not s.priorities and not s.failures


def test_timeout_retry_keeps_original_answer_and_original_question(monkeypatch):
    s=opening()
    class Down:
        def turn(self,request):raise AssessmentError('Synthetic request timeout',code='timeout')
    s.send(DEFINITION,Down())
    original=s.failed_turn_id
    for text in ('retry',DEFINITION):
        s.send(text,Down())
        assert s.failed_turn_id==original and s.objective=='drone_description'
        assert 'drone_description' not in s.fn.coverage and not s.fn.unresolved_gaps
        assert 'reword' in s.messages[-1]['text'] and 'clarify' not in s.messages[-1]['text']
    requests=[]
    def output(payload,_):
        requests.append(payload)
        return reply(payload)
    install_http(monkeypatch,output)
    s.send('retry',ChatClient())
    assert s.objective=='drone_uses' and not s.failed_turn_id
    assert requests[0]['answer']==DEFINITION and requests[0]['current_answer_id']==original
    assert requests[0]['last_question']=='In your own words, what is a drone?'
    assert len([row for row in s.active_evidence() if row['text']==DEFINITION])==1


def test_changed_answer_after_failure_is_interpreted_against_actual_question(monkeypatch):
    s=opening()
    class Down:
        def turn(self,request):raise AssessmentError('Synthetic connection failure',code='transport')
    s.send(DEFINITION,Down())
    requests=[]
    def output(payload,_):requests.append(payload);return reply(payload)
    install_http(monkeypatch,output)
    s.send('It flies with no pilot on board.',ChatClient())
    assert requests[0]['last_question']=='In your own words, what is a drone?'
    assert s.objective=='drone_uses' and not s.failed_turn_id


@pytest.mark.parametrize('body',['not json',{'message':'What else?'}])
def test_repeated_malformed_output_never_advances_or_labels_respondent_uncertain(monkeypatch,body):
    calls=install_http(monkeypatch,lambda *_:body)
    s=opening();s.send(DEFINITION,ChatClient())
    assert s.objective=='drone_description' and s.failed_turn_id
    assert 'drone_description' not in s.fn.coverage and not s.fn.unresolved_gaps
    assert s.messages[-1]['act']=='failure' and s.failures[-1]['code'] in {'schema','evidence'}
    assert len([path for path,_ in calls if path=='/v1/chat/completions'])==2
    assert s.metrics[-1]['diagnostics'] and 'not json' not in json.dumps(s.metrics)


def test_unused_private_model_wording_is_still_screened(monkeypatch):
    def output(payload,_):
        result=reply(payload);result['message']='Alice Example attended a meeting.'
        return result
    install_http(monkeypatch,output)
    s=opening();s.send(DEFINITION,ChatClient())
    assert s.objective=='drone_description' and s.failed_turn_id
    assert 'Alice Example' not in json.dumps(s.export())
    assert 'drone_description' not in s.fn.coverage


def test_skip_after_technical_failure_cannot_retry_previous_goal(monkeypatch):
    install_http(monkeypatch,lambda *_:'not json')
    s=opening();s.send(DEFINITION,ChatClient());s.send('skip',ChatClient())
    assert s.objective=='drone_uses' and not s.failed_turn_id
    s.send('retry',ChatClient())
    assert s.objective=='drone_uses' and s.messages[-1]['act']=='recovery'


@pytest.mark.presidio_live
def test_real_privacy_allows_complete_fn_client_pipeline_for_clear_citizen_answers(monkeypatch):
    from iam_sra.privacy import detector
    detector()
    install_http(monkeypatch,lambda payload,_:reply(payload))
    s=opening();client=ChatClient()
    for answer in (DEFINITION,USES):s.send(answer,client)
    assert s.objective=='healthcare_awareness' and not s.failures
    assert all(metric['generation_calls']==1 for metric in s.metrics)


@pytest.mark.parametrize('container',[
    lambda value:{'user':{'current_answer_id':value}},
    lambda value:{'user':{'original_context':[{'id':value}]}},
    lambda value:{'interpretation':{'coverage':[{'evidence_id':value}]}},
    lambda value:{'coverage':[{'evidence_id':value}]},
    lambda value:{'choices':[{'message':{'content':json.dumps({'interpretation':{'coverage':[{'evidence_id':value}]}})}}]},
])
def test_generated_fn_ids_are_metadata_but_names_and_answer_text_remain_screened(monkeypatch,container):
    from iam_sra import privacy
    class FlagNames:
        def analyze(self,*,text,**kwargs):
            return [privacy.Finding('PERSON',0,len(text))] if text in {'m16','Alice Example'} else []
    monkeypatch.setattr(privacy,'detector',lambda:FlagNames())
    privacy.require_safe_data(container('m16'))
    with pytest.raises(privacy.PrivacyError):privacy.require_safe_data(container('Alice Example'))
    for value in ({'answer':'m16'},{'user':{'answer':'m16'}},{'quote':'m16'}):
        with pytest.raises(privacy.PrivacyError):privacy.require_safe_data(value)


def test_priority_selection_with_two_iam_cc_indicator_concerns(monkeypatch):
    """Preserve two citizen concerns related to actual IAM-CC indicators."""

    def output(payload, attempt):
        return reply(payload, topics=['noise', 'privacy'])

    install_http(monkeypatch, output)

    session = opening()
    session._ask_fn(session.fn.current('citizen', 'short', 'priorities'))

    session.send(
        'Noise and privacy matter most to me.',
        ChatClient()
    )

    assert {p['topic'] for p in session.priorities} == {
        'noise',
        'privacy',
    }

    assert not session.failures


def test_top_level_answer_quote_is_owned_by_python(monkeypatch):
    """A bad LLM echo must not reject otherwise grounded evidence."""

    def output(payload, attempt):
        result = reply(payload)
        result['interpretation']['answer_quote'] = (
            'A paraphrase that was not in the original response.'
        )
        return result

    calls = install_http(monkeypatch, output)

    s = opening()
    s.send(DEFINITION, ChatClient())

    assert s.objective == 'drone_uses'
    assert not s.failures
    assert s.fn.coverage['drone_description']['status'] == 'explored'

    generations = [
        path for path, _ in calls
        if path == '/v1/chat/completions'
    ]

    assert len(generations) == 1


def test_server_owned_answer_quote_does_not_accept_fabricated_claim(monkeypatch):
    """Repairing the answer anchor must not launder false evidence."""

    def output(payload, attempt):
        result = reply(payload)

        result['interpretation']['answer_quote'] = (
            'A paraphrase not in the original response.'
        )

        result['interpretation']['coverage'][0]['quote'] = (
            'This evidence quotation was never provided.'
        )

        return result

    calls = install_http(monkeypatch, output)

    s = opening()
    s.send(DEFINITION, ChatClient())

    assert s.objective == 'drone_description'
    assert s.failed_turn_id
    assert 'drone_description' not in s.fn.coverage

    generations = [
        path for path, _ in calls
        if path == '/v1/chat/completions'
    ]

    assert len(generations) == 2
