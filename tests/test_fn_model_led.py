"""Focused invariants for the opt-in model-led FN interview strategy."""
from copy import deepcopy

import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.chat_session import ChatSession
from iam_sra.chat_score import profile_match_schema, validate_profile_match
from iam_sra.chat_policy import rubric
from iam_sra.fn_interview import FNInterview
from indicator_fixtures import bank
from fn_fixture import reply


def _start(monkeypatch, depth='short'):
    monkeypatch.setenv('IAM_CHAT_INTERVIEW_STRATEGY','model_led_fn')
    s=ChatSession(bank(),depth,synthetic=True)
    return s


class PlanningClient:
    def __init__(self, target, question, *, kind='yes', status='explored', coverage=None, action='advance'):
        self.target=target;self.question=question;self.kind=kind;self.status=status
        self.coverage=coverage;self.action=action

    def turn(self,request):
        coverage=deepcopy(self.coverage)
        if coverage:
            for item in coverage:
                if item.get('evidence_id')=='m-test':item['evidence_id']=request['current_answer_id']
        out=reply(request,kind=self.kind,status=self.status,action=self.action,coverage=coverage)
        out['message']=self.question
        out['interpretation']['next_goal_id']=self.target
        out['interpretation']['question_purpose']='Resolve the next material evidence question.'
        return out


def _onboard_citizen(s,client):
    s.send('A. Citizen',client)
    s.send('Madrid',client)
    assert s.objective=='drone_recognition'


def _complete_pre_topic_stages(s):
    stages=s.fn.stages(s.profile,s.depth)
    topic_index=next(i for i,stage in enumerate(stages) if any(q['id'] in {
        'open_priorities','open_more','different_impacts','requirements_open'}
        for q in stage['questions']))
    for stage_index,stage in enumerate(stages[:topic_index]):
        for node_index,node in enumerate(stage['questions']):
            s.fn.record(node['id'],f'm-pre-{stage_index}-{node_index}','unknown','uncertain')


def test_strategy_is_opt_in_and_snapshot_contains_method_not_questionnaire(monkeypatch):
    monkeypatch.delenv('IAM_CHAT_INTERVIEW_STRATEGY',raising=False)
    baseline=FNInterview()
    assert baseline.strategy=='controller_fn'
    led=_start(monkeypatch)
    snap=led.fn.snapshot('citizen','short','drone_recognition',led.context,[],model_led_active=True)
    assert snap['strategy']=='model_led_fn' and snap['model_led_active']
    assert set(snap['allowed_objectives'])=={q['id'] for q in led.fn.nodes('citizen','short')}
    assert snap['stage_ledger'] and all('canonical_question' not in goal for stage in snap['stage_ledger'] for goal in stage['goals'])


@pytest.mark.parametrize(('answer','kind','target','question'),[
    ('Yes, I know what a drone is.','yes','drone_description','How would you describe it to someone who has not seen one?'),
    ('No, I am not familiar with drones.','no','drone_explanation','Would a brief explanation be helpful before we continue?'),
])
def test_same_question_can_lead_to_answer_dependent_valid_objectives(monkeypatch,answer,kind,target,question):
    s=_start(monkeypatch);onboarding=PlanningClient(None,'')
    _onboard_citizen(s,onboarding)
    client=PlanningClient(target,question,kind=kind)
    s.send(answer,client)
    assert s.objective==target
    if answer.startswith('No,'):
        assert 'Would you like a short explanation?' in s.messages[-1]['text']
        assert 'explanation' in s.messages[-1]['text'].casefold()
    else:
        assert s.messages[-1]['text']==question
    assert s.messages[-1]['source']['wording']=='Qwen proposed; FN harness validated'
    accepted=[e for e in s.routing_events if e['event']=='model_led_question_accepted']
    assert accepted[-1]['objective_id']==target


def test_negative_drone_recognition_cannot_skip_fn_explanation_offer(monkeypatch):
    s=_start(monkeypatch);_onboard_citizen(s,PlanningClient(None,''))
    # Even if Qwen proposes moving to healthcare awareness, the controller
    # requires FN's optional explanation offer after explicit unfamiliarity.
    s.send('No, I do not know what a drone is.',PlanningClient('healthcare_awareness',
        'Have you heard of healthcare drone services?',kind='no'))
    assert s.objective=='drone_explanation'
    assert 'explanation' in s.messages[-1]['text'].casefold()
    assert s.fn.coverage['drone_recognition']['status'] in {'explored','unknown'}


def test_plain_language_drone_unfamiliarity_triggers_explanation_offer_immediately(monkeypatch):
    s=_start(monkeypatch);_onboard_citizen(s,PlanningClient(None,''))
    answer="I don't know what a drone is. I've never heard the term before."
    s.send(answer,PlanningClient('healthcare_awareness',
        'Before today, had you heard about healthcare drone deliveries?',kind='substantive'))
    assert s.objective=='drone_explanation'
    assert 'short explanation' in s.messages[-1]['text'].casefold()
    assert s.fn.coverage['drone_recognition']['status']=='unknown'
    assert s.fn.facts['drone_recognition']=='uncertain'


def test_one_answer_can_ground_multiple_applicable_goals_and_avoid_reasking(monkeypatch):
    s=_start(monkeypatch);_onboard_citizen(s,PlanningClient(None,''))
    answer='Yes, a drone is an aircraft without a pilot, and I have heard of photography uses.'
    eid='m-test'
    coverage=[{'goal':goal,'evidence_id':eid,'quote':answer,'status':'explored',
               'answer_kind':'yes' if goal=='drone_recognition' else 'substantive'}
              for goal in ('drone_recognition','drone_description','drone_uses')]
    client=PlanningClient('healthcare_awareness','Before today, had you heard of healthcare deliveries?',
        kind='yes',coverage=coverage)
    s.send(answer,client)
    assert {'drone_recognition','drone_description','drone_uses'} <= set(s.fn.coverage)
    assert s.objective=='healthcare_awareness'


def test_model_led_reuses_partial_drone_description_without_legacy_adaptive_mode(monkeypatch):
    monkeypatch.delenv('IAM_CHAT_ADAPTIVE_MODE',raising=False)
    s=_start(monkeypatch);_onboard_citizen(s,PlanningClient(None,''))
    answer=("I think a drone is a flying machine, maybe like a small airplane. "
            "I've seen them in videos but never in person. I'm not sure how they work or what they're used for.")
    coverage=[{'goal':'drone_recognition','evidence_id':'m-test','quote':answer,
        'status':'explored','answer_kind':'partial'}]
    s.send(answer,PlanningClient('healthcare_awareness',
        'Before today, had you heard about healthcare drone deliveries?',kind='partial',coverage=coverage))
    assert s.fn.coverage['drone_description']['status']=='explored'
    assert s.fn.facts['drone_description']=='partial'
    assert s.fn.coverage['drone_description']['evidence_ids']==[s.active_evidence()[-1]['id']]
    assert any(event.get('event')=='explicit_prior_evidence_reused'
        and event.get('goal')=='drone_description' for event in s.routing_events)
    assert s.objective=='healthcare_awareness'


def test_conclusion_proposal_cannot_bypass_fn_goals(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short'
    s.context['city']='Madrid';s.stage='conversation';s.objective='drone_recognition'
    s.fn.record('area','m1','explored');s.fn.record('drone_recognition','m2','explored','yes')
    s.fn.record('citizen_duration','m3','explored')
    result={'message':'Thank you.','interpretation':{'action':'conclude','next_goal_id':None,
        'question_purpose':'The goals are complete.'}}
    s._model_led_route(result)
    assert s.stage=='conversation'
    assert s.objective=='healthcare_awareness'
    assert s.messages[-1]['act']=='question'
    assert s._last_decision['model_led_transition']['rejection_reason']=='required_fn_stages_remain'


def test_model_led_allows_question_selection_across_unresolved_stages(monkeypatch):
    s=_start(monkeypatch);_onboard_citizen(s,PlanningClient(None,''))
    client=PlanningClient('opinion','Overall, what do you think about this service?',kind='yes')
    s.send('Yes, drones can be useful.',client)
    assert s.objective=='opinion'
    assert s._last_decision['model_led_transition']['accepted'] is True


def test_completion_requires_each_fn_stage_considered_not_every_question(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    for index,stage in enumerate(s.fn.stages('citizen','short')):
        node=next((q for q in stage['questions'] if s.fn.applicable(q,s.concerns)),None)
        if node:s.fn.record(node['id'],f'm{index+1}','explored')
    assert not s.fn.model_led_unconsidered_stages('citizen','short',s.concerns)
    assert s.fn.model_led_gaps('citizen','short',s.concerns)  # unasked optional/detail objectives remain
    result={'message':'Thank you for sharing your perspective.',
        'interpretation':{'action':'conclude','next_goal_id':None,'question_purpose':'All FN stages were considered.'}}
    s._report=lambda *args,**kwargs:setattr(s,'stage','ended')
    s._model_led_route(result)
    assert s.stage=='ended'
    assert s._last_decision['model_led_transition']['accepted'] is True


def test_stage_ledger_and_export_separate_considered_from_goal_completion(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    first=s.fn.stages('citizen','short')[0]['questions'][0]
    s.fn.record(first['id'],'m1','explored')
    snap=s.fn.snapshot('citizen','short',first['id'],{},[],model_led_active=True)
    assert snap['stage_ledger'][0]['methodological_status']=='considered'
    progression=s.fn.export('citizen','short',[],model_led=True)
    assert progression['stages'][0]['status']=='explored'
    assert progression['stages'][0]['methodological_status']=='considered'


def test_retired_consistency_annotation_does_not_replace_transcript_semantics():
    s=ChatSession(bank(),synthetic=True);s.profile='organisational'
    anchors=rubric(s.bank,'organisational','short')['anchors']
    payload={'anchors':anchors,'originals':[{'id':'m7','text':'A supervised pilot was completed; roles and procedures were tested.'}]}
    value={'selected_anchor_id':anchors[2]['id'],'boundary_direction':'higher','alternative_anchor_id':None,
        'citations':[{'evidence_id':'m7'}],
        'explanation':'The unit has identified requirements and gaps.',
        'boundary':'No planning or preparation has been demonstrated.',
        'material_conflict':False,'evidence_incomplete':False,
        'consistency_check':'contradiction','consistency_evidence_ids':['m7']}
    # A legacy annotation no longer decides the assessment. The LLM receives
    # the complete dialogue and makes the semantic comparison; Python validates
    # only registered anchor/evidence references and adjacent-level direction.
    assert validate_profile_match(value,payload)['selected_anchor_id']==anchors[2]['id']


def test_model_led_score_schema_is_compact_and_constrains_registered_ids():
    schema=profile_match_schema({'anchors':[{'id':'org-1'}],
        'originals':[{'id':'m7','text':'Reported pilot.'}]})
    assert not {'consistency_check','consistency_evidence_ids','alternative_anchor_id'} & set(schema['properties'])
    assert schema['properties']['citations']['items']['$ref'].endswith('/ProfileCitation')
    assert schema['$defs']['ProfileCitation']['properties']['evidence_id']['enum']==['evidence-1']


def test_explicit_drone_explanation_is_supplied_once_without_becoming_prior_knowledge(monkeypatch):
    class ExplanationClient(PlanningClient):
        def turn(self,request):
            out=reply(request,kind='uncertain',status='unknown',action='explain')
            out['message']='Before today, had you heard about drones transporting healthcare items?'
            out['interpretation']['answer_polarity']='uncertain'
            out['interpretation']['next_goal_id']='healthcare_awareness'
            out['interpretation']['information_request']='drone_definition'
            out['interpretation']['information_request_quote']='Could you explain it simply?'
            return out
    s=_start(monkeypatch);_onboard_citizen(s,PlanningClient(None,''))
    client=ExplanationClient('healthcare_awareness','Before today, had you heard about healthcare drone services?')
    s.send("I don't know what a drone is. Could you explain it simply?",client)
    supplied=[m for m in s.messages if m.get('act')=='supplied_information']
    assert len(supplied)==1
    assert supplied[0]['text'].startswith('A drone is an aircraft that can fly without a pilot sitting inside it.')
    exposure=s.exposures[-1]
    assert exposure['prior_knowledge'] is False and exposure['newly_supplied_information'] is True
    assert exposure['request_evidence_id'] in s.fn.coverage['drone_recognition']['evidence_ids']
    assert s.fn.coverage['drone_recognition']['status']=='unknown'
    assert s.objective=='healthcare_awareness'
    assert not any('Would you like' in m['text'] for m in s.messages)
    assert s.fn.coverage['drone_recognition']['status']=='unknown'
    assert not s.fn.coverage.get('drone_description')


def test_mixed_explicit_requests_get_bounded_answers_and_separate_exposures(monkeypatch):
    from iam_sra.chat_session import ChatSession
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.objective='healthcare_awareness';s.context['city']='Coimbra'
    text="I don't know what a drone is. Could you explain it, and give an example of how a clinic sample could reach a lab?"
    row={'id':'m-request','text':text}
    result={'interpretation':{'information_request':'drone_definition',
        'information_request_quote':'Could you explain it'},'source_ids':[]}
    assert s._respond_to_information_need(text,result,row,'healthcare_awareness',{})
    supplied=next(m for m in reversed(s.messages) if m.get('act')=='supplied_information')
    assert 'aircraft that can fly without a pilot sitting inside it' in supplied['text']
    assert 'clinic' in supplied['text'] and 'laboratory' in supplied['text']
    assert len(s.exposures)==2
    assert {e['categories'][0] for e in s.exposures}=={'drone_definition','sample_delivery_example'}
    assert all(e['request_evidence_id']=='m-request' and e['prior_knowledge'] is False
               and e['newly_supplied_information'] is True for e in s.exposures)


def test_no_question_means_no_unsolicited_background(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.objective='healthcare_awareness';s.context['city']='Coimbra'
    text='I had not heard about healthcare drones before.'
    assert not s._respond_to_information_need(text,{'interpretation':{}},{'id':'m-noask','text':text},
                                              'healthcare_awareness',{})
    assert not s.exposures


def test_model_information_label_cannot_add_definition_absent_from_quoted_request(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.objective='healthcare_awareness';s.context['city']='Coimbra'
    text='Could you explain how a medical sample might get from a clinic to a lab?'
    row={'id':'m-request','text':text}
    result={'interpretation':{'information_request':'drone_definition',
        'information_request_quote':text},'source_ids':[]}
    assert s._respond_to_information_need(text,result,row,'healthcare_awareness',{})
    supplied=next(m for m in reversed(s.messages) if m.get('act')=='supplied_information')
    assert 'clinic' in supplied['text'] and 'laboratory' in supplied['text']
    assert 'aircraft that can fly without a pilot' not in supplied['text']
    assert [e['categories'][0] for e in s.exposures]==['sample_delivery_example']


def test_information_answer_does_not_repeat_open_question_after_invalid_plan(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context.update(city='Coimbra',scope_status='respondent_described')
    s.objective='healthcare_awareness';s.fn.record('area','m-area','explored')
    text='I do not know how this works. Could you explain medical deliveries?'
    row=s._user(text)
    result={'message':'', '_quality_issues':['eligibility'],
        '_model_led_plan_rejected':'invalid_message',
        'interpretation':{'action':'advance','next_goal_id':'healthcare_awareness',
            'question_purpose':'','coverage':[]}}
    assert s._respond_to_information_need(text,result,row,'healthcare_awareness',{})
    s.fn.record('healthcare_awareness',row['id'],'unresolved','uncertain')
    s._last_decision={}
    s._model_led_route(result)
    assert s.messages[-1]['text'] != s.fn.current(s.profile,s.depth,'healthcare_awareness')['canonical_question']
    assert s.fn.coverage['healthcare_awareness']['status']=='unresolved'


def test_bounded_question_generation_failure_retains_answer_and_uses_fn_bridge(monkeypatch):
    from iam_sra.assessment import AssessmentError
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context.update(city='Coimbra',scope_status='respondent_described')
    for goal in ('area','citizen_duration','drone_recognition','drone_description','drone_uses',
                 'drone_explanation','healthcare_awareness','local_awareness'):
        s.fn.record(goal,f'm-{goal}','unknown','uncertain')
    s.objective='decisions'
    class InvalidQuestionClient:
        last_metrics={'generation_calls':2};last_diagnostics=[];last_context_selection={}
        def turn(self,request):raise AssessmentError('Generated question invalid.',code='eligibility',field='message')
    answer='I do not know how decisions about a service would be made here.'
    s._fn_turn(answer,InvalidQuestionClient())
    assert s.active_evidence()[-1]['text']==answer
    assert s.fn.coverage['decisions']['status']=='unresolved'
    assert s.failed_turn_id is None and s.stage=='conversation'
    assert s.objective!='decisions'
    assert s.messages[-1]['act']=='authored_fallback'
    assert s.routing_events[-1]['event']=='model_question_recovered'
    s._model_led_route({'message':'How are decisions made?','interpretation':{
        'action':'advance','next_goal_id':'decisions','question_purpose':'Repeat unresolved question.'}})
    assert s.objective!='decisions'


def test_documented_unresolved_goal_is_not_reasked_or_counted_as_readiness(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short'
    s.fn.record('area','m-area','unresolved','uncertain')
    assert 'area' not in s.fn.model_led_gaps('citizen','short',[])
    assert 'context' not in {stage['id'] for stage in
        s.fn.model_led_unconsidered_stages('citizen','short',[])}
    exported=s.fn.export('citizen','short',[],model_led=True)
    context=next(stage for stage in exported['stages'] if stage['id']=='context')
    area=next(goal for goal in context['goals'] if goal['id']=='area')
    assert area['status']=='unresolved' and context['methodological_status']=='considered'
    assert 'area' in exported['unresolved_gaps']


def test_model_led_cannot_repeat_prior_knowledge_probe_after_definition_was_supplied(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context['city']='Madrid';s.objective='drone_recognition'
    s.fn.record('area','m1','explored');s.fn.record('citizen_duration','m2','explored')
    s.fn.record('drone_recognition','m3','unknown','uncertain')
    s.fn.record('drone_description','m3','unknown','uncertain')
    s.fn.record('drone_explanation','m3','provided','provided')
    s._model_led_route({'message':'Could you explain what a drone is?',
        'interpretation':{'action':'follow_up','next_goal_id':'drone_recognition',
            'question_purpose':'Ask the participant to define a drone again.'}})
    assert s._last_decision['model_led_transition']['accepted'] is False
    assert s._last_decision['model_led_transition']['rejection_reason']=='follow_up_not_materially_unresolved'
    assert s.objective!='drone_recognition'


@pytest.mark.parametrize(('profile','depth','later_goal'),[
    ('citizen','short','opinion'),('citizen','extended','opinion'),
    ('organisational','short','planning'),('technical','short','controlled')])
def test_fn_suggested_issue_prompt_is_used_when_no_concern_was_raised(monkeypatch,profile,depth,later_goal):
    s=_start(monkeypatch,depth);s.profile=profile;s.depth=depth;s.stage='conversation'
    s.context.update({'city':'Madrid','organisation_or_unit':'planning unit',
        'responsibilities':'advisory role','technical_object':'drone delivery subsystem'})
    _complete_pre_topic_stages(s)
    flow=s.fn.nodes(profile,depth)
    open_ids={'open_priorities','open_more','different_impacts','requirements_open'}
    for node in flow:
        if node['id'] in open_ids and s.fn.applicable(node,s.concerns):
            s.fn.record(node['id'],'m-open','explored')
    s.objective='open_more'
    result={'message':'Could you describe another readiness activity?',
        'interpretation':{'action':'advance','next_goal_id':later_goal,'question_purpose':'Explore another issue.'}}
    s._model_led_route(result)
    menu_id='priorities' if profile=='technical' else 'suggested_topics'
    assert s.objective==menu_id
    menu_node=s.fn.current(profile,depth,menu_id)
    assert menu_node['canonical_question'] in s.messages[-1]['text']
    assert any(row.startswith('• ') for row in s.messages[-1]['text'].splitlines())
    assert s.fn.coverage[menu_id]['status']=='provided' if profile!='technical' else menu_id not in s.fn.coverage
    assert s._last_decision['topic_sequence_bridge']['goal']==menu_id


@pytest.mark.parametrize(('profile','depth','later_goal'),[
    ('citizen','short','opinion'),('organisational','short','planning'),('technical','short','controlled')])
def test_fn_keeps_open_discussion_before_suggested_topics(monkeypatch,profile,depth,later_goal):
    s=_start(monkeypatch,depth);s.profile=profile;s.depth=depth;s.stage='conversation'
    s.context.update({'city':'Madrid','organisation_or_unit':'planning unit',
        'responsibilities':'advisory role','technical_object':'delivery subsystem'})
    _complete_pre_topic_stages(s)
    # Model routing is called after an answer. Keep the current answer in an
    # earlier, already-considered stage so open_priorities remains eligible.
    s.objective=next(q['id'] for stage in s.fn.stages(profile,depth)
        for q in stage['questions'] if q['id'] in s.fn.coverage)
    s._model_led_route({'message':'What issue should we discuss?',
        'interpretation':{'action':'advance','next_goal_id':later_goal,'question_purpose':'Move to later section.'}})
    assert s.objective=='open_priorities'
    assert s._last_decision['topic_sequence_bridge']['goal']=='open_priorities'


def test_model_led_candidate_set_excludes_closed_and_inapplicable_goals(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short'
    s.fn.record('area','m-area','explored')
    s.fn.record('drone_recognition','m-recognition','explored','yes')
    s.fn.asked.extend(['drone_recognition','healthcare_awareness'])
    candidates={n['id'] for n in s.fn.model_led_next_objectives('citizen','short',s.concerns,'healthcare_awareness')}
    assert 'drone_recognition' not in candidates
    assert 'healthcare_awareness' not in candidates
    assert 'drone_explanation' not in candidates
    assert 'conditions' in candidates


def test_model_led_candidate_set_is_bounded_and_preserves_stage_and_priority_choices(monkeypatch):
    fn=FNInterview();stages=[{'id':f'stage-{i}'} for i in range(3)]
    nodes=[{'id':f'g{stage}-{index}'} for stage in range(3) for index in range(8)]
    stage_by_goal={node['id']:f"stage-{node['id'][1]}" for node in nodes}
    monkeypatch.setattr(fn,'nodes',lambda profile,depth:nodes)
    monkeypatch.setattr(fn,'stages',lambda profile,depth:stages)
    monkeypatch.setattr(fn,'stage_for',lambda profile,depth,goal:{'id':stage_by_goal[goal]})
    monkeypatch.setattr(fn,'applicable',lambda node,concerns:True)
    monkeypatch.setattr(fn,'_priority_relevant',lambda node,concerns:node['id'].endswith('7'))
    selected=fn.model_led_next_objectives('citizen','short',[{'selected_priority':True}])
    assert len(selected)==16
    assert {stage_by_goal[node['id']] for node in selected}=={'stage-0','stage-1','stage-2'}
    assert all(f'g{stage}-7' in {node['id'] for node in selected} for stage in range(3))


def test_invalid_next_question_preserves_valid_evaluation_evidence(monkeypatch):
    """Question validation cannot erase the respondent's accepted evidence."""
    from iam_sra.chat_client import ChatClient
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context.update(city='Coimbra',scope_status='respondent_described')
    s.objective='evaluation_evidence'
    s.fn.record('area','m-area','explored')
    s.fn.record('drone_recognition','m-recognition','explored','yes')
    answer='I would want an independent comparison of noise measurements and delivery times.'
    s._ask_fn(s.fn.current('citizen','short','evaluation_evidence'))
    def controlled_request(self, http_client, stage, system, request, schema, validator, retry_hint=None):
        raw=reply(request,kind='substantive',status='explored',action='advance',coverage=[{
            'goal':'evaluation_evidence','evidence_id':request['current_answer_id'],'quote':answer,
            'status':'explored','answer_kind':'substantive'}])
        raw['message']='Thank you.'  # invalid next-question wording, valid interpretation
        raw['interpretation']['next_goal_id']='evaluation_evidence'
        return validator(raw)
    monkeypatch.setattr(ChatClient,'_request',controlled_request)
    s._fn_turn(answer,ChatClient())
    assert s.fn.coverage['evaluation_evidence']['status']=='explored'
    assert s.objective!='evaluation_evidence'
    assert s._last_decision['next_goal_fallback']['fallback_source']=='eligible_fn_objective'


def test_grounded_multi_concerns_survive_missing_model_classification(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.objective='open_priorities'
    answer='I am concerned about noise near homes and who would be accountable if something went wrong.'
    row={'id':'m-concerns','text':answer}
    interpretation={'topics':[{'topic':'noise concerns','quote':answer,'topic_type':'other'}]}
    s._recover_explicit_topics(row,interpretation)
    # The explicit recovery adds the distinct accountability clause; label
    # variants of noise remain one issue.
    assert len(interpretation['topics'])==2
    s._fn_topics(row,interpretation)
    concerns=[c for c in s.concerns if c['topic_type']=='concern']
    assert {s._topic_identity(c['topic']) for c in concerns}=={'noise','accountability'}
    assert all('m-concerns' in c['evidence_ids'] for c in concerns)
    assert not any(c['selected_priority'] for c in concerns)


def test_multiple_concerns_route_to_natural_priority_choice(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.objective='open_priorities'
    _complete_pre_topic_stages(s)
    s.concerns=[{'topic':'noise','topic_type':'concern','evidence_ids':['m1'],'kind':'emerging_topic'},
        {'topic':'accountability','topic_type':'concern','evidence_ids':['m1'],'kind':'emerging_topic'}]
    s.fn.record('area','m0','explored')
    for goal in ('drone_recognition','drone_description','drone_uses','healthcare_awareness','local_awareness'):
        s.fn.record(goal,'m0','unknown','uncertain')
    s.fn.record('open_priorities','m1','explored')
    s.fn.record('open_more','m1','explored')
    s.fn.record('different_impacts','m1','explored')
    bridge=s._required_topic_sequence_goal('advance','evaluation_evidence',None)
    assert bridge and bridge['id']=='priorities'


def test_topic_bridge_never_reopens_an_asked_priority_goal_or_menu_after_selection(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    _complete_pre_topic_stages(s)
    s.concerns=[{'topic':'noise','topic_type':'concern','evidence_ids':['m1'],'kind':'emerging_topic',
                 'selected_priority':True}]
    for goal in ('open_priorities','open_more','different_impacts'):
        s.fn.record(goal,'m1','explored')
    s.fn.record('priorities','m2','explored');s.fn.asked.extend(['priorities','suggested_topics'])
    assert s._required_topic_sequence_goal('advance','evaluation_evidence',None) is None


def test_contextless_problem_question_uses_registered_scenario_without_reinterpreting_answer(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context.update(city='Coimbra',scope_status='respondent_described')
    s.objective='evaluation_evidence';s.fn.asked.append('evaluation_evidence')
    s.fn.record('area','m-area','explored')
    _complete_pre_topic_stages(s)
    for goal in ('open_priorities','open_more','different_impacts'):
        s.fn.record(goal,'m-topic','explored')
    s.concerns=[{'topic':'accountability','topic_type':'concern','evidence_ids':['m-topic'],
                 'kind':'emerging_topic','selected_priority':True}]
    node=s.fn.current('citizen','short','problem_action')
    assert node is not None
    s._model_led_route({'message':'What would you do?', 'interpretation':{
        'action':'advance','next_goal_id':'problem_action','answer_kind':'substantive',
        'question_purpose':'Respond to a problem.'}})
    assert s.objective=='problem_action'
    assert node['preface'] in s.messages[-1]['text']
    assert node['canonical_question'] in s.messages[-1]['text']
    assert s.messages[-1]['text'].index(node['preface']) < s.messages[-1]['text'].index(node['canonical_question'])
    assert 'problem_scenario_missing' in str(s.routing_events)


def test_after_drone_definition_exposure_controller_will_not_repeat_definition_question(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context.update(city='Coimbra',scope_status='respondent_described')
    s.objective='noise_understanding';s.fn.asked.append('noise_understanding')
    s.exposures=[{'kind':'FN_explanation','categories':['drone_definition'],'prior_knowledge':False}]
    s.concerns=[{'topic':'noise','topic_type':'concern','evidence_ids':['m1'],'kind':'emerging_topic',
                 'selected_priority':True}]
    s._model_led_route({'message':'Could you explain what a drone is so I can understand noise?',
        'interpretation':{'action':'advance','next_goal_id':'accountability','answer_kind':'substantive',
                          'question_purpose':'Discuss responsibility.'}})
    assert s.objective!='noise_understanding'
    assert 'Could you explain what a drone is' not in s.messages[-1]['text']
    assert s._last_decision.get('fallback_used') is True


def test_explicit_uncertainty_closes_current_goal_instead_of_repeating_followup(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context.update(city='Coimbra',scope_status='respondent_described')
    _complete_pre_topic_stages(s)
    for goal in ('open_priorities','open_more','different_impacts'):
        s.fn.record(goal,'m-topic','explored')
    s.concerns=[{'topic':'noise','topic_type':'concern','evidence_ids':['m-topic'],
                 'kind':'emerging_topic','selected_priority':True}]
    s.fn.record('priorities','m-topic','explored')
    s.objective='priority_understanding';s.fn.asked.append('priority_understanding')
    s.fn.record('priority_understanding','m-uncertain','unknown','uncertain')
    s._model_led_route({'message':'Could you explain what a drone is so I can understand your point?',
        'interpretation':{'action':'follow_up','next_goal_id':'priority_understanding',
            'answer_kind':'uncertain','question_purpose':'The respondent said they do not know.'}})
    assert s.objective!='priority_understanding'


def test_boundary_direction_resolves_adjacent_registered_anchor_without_wording_template():
    anchors=rubric(bank(),'citizen','short')['anchors']
    selected=next(a for a in anchors if a['level']==5)
    adjacent=next(a for a in anchors if a['level']==4)
    wrong=next(a for a in anchors if a['level']==7)
    payload={'anchors':anchors,'originals':[{'id':'m1','text':'I proposed safeguards.'}]}
    value={'selected_anchor_id':selected['id'],'boundary_direction':'lower',
        'citations':[{'evidence_id':'m1'}],'explanation':'The respondent proposed safeguards.',
        'boundary':f"Compared with {adjacent['label']} ({wrong['id']}), the respondent has not shown this.",
        'material_conflict':False,'evidence_incomplete':False}
    validated=validate_profile_match(value,payload)
    assert validated['alternative_anchor_id']==adjacent['id']

    selected5=next(a for a in anchors if a['level']==5)
    adjacent4=next(a for a in anchors if a['level']==4)
    value['selected_anchor_id']=selected5['id']
    value['boundary_direction']='lower'
    value['boundary']='The lower boundary is unclear; the respondent has not shown trade-off evaluation required for higher levels.'
    assert validate_profile_match(value,payload)['alternative_anchor_id']==adjacent4['id']

    value['boundary']='The respondent has not shown the Influence capability.'
    # Free prose is not re-parsed as a second scoring schema. Python adds the
    # official adjacent-level heading from the registered scale.
    assert validate_profile_match(value,payload)['alternative_anchor_id']==adjacent4['id']

    value['boundary']='The next level (Influence, level 7) requires evidence that a preference changed a decision.'
    assert validate_profile_match(value,payload)['alternative_anchor_id']==adjacent4['id']

    value['boundary']='Critical engagement'
    assert validate_profile_match(value,payload)['alternative_anchor_id']==adjacent4['id']

    value['boundary_direction']='higher'
    value['boundary']='Co-design (level 5) is supported. The next level, level 6, needs demonstrated evaluation of options and feedback.'
    assert validate_profile_match(value,payload)['alternative_anchor_id']==next(a['id'] for a in anchors if a['level']==6)


def test_crl_scoring_context_contains_participation_boundary_and_full_dialogue():
    anchors=rubric(bank(),'citizen','short')['anchors']
    selected=next(a for a in anchors if a['level']==7)
    adjacent=next(a for a in anchors if a['level']==6)
    payload={'profile':'citizen','anchors':anchors,'originals':[{
        'id':'m36','objective':'evaluation_evidence','evidence_mode':'open_or_other',
        'text':'Compare reliability, cost and impacts with road transport using independent evidence.'}]}
    value={'selected_anchor_id':selected['id'],'boundary_direction':'lower',
        'citations':[{'evidence_id':'m36'}],
        'explanation':'The respondent wants independent evidence to compare options and has shown that it informed a real change.',
        'boundary':'Informed evaluation compares options; actual contribution to a decision is not shown.',
        'material_conflict':False,'evidence_incomplete':False}
    payload['dialogue']=[
        {'id':'turn-1','role':'assistant','text':'Did this evidence affect any actual decision?','active':True},
        {'id':'turn-2','role':'respondent','text':payload['originals'][0]['text'],'active':True,
         'in_reply_to':'turn-1'}]
    from iam_sra.chat_score import compact_score_request
    wire=compact_score_request(payload)
    assert wire['dialogue'][0]['role']=='assistant'
    assert wire['dialogue'][1]['in_reply_to']=='turn-1'
    assert 'objective' not in wire['originals'][0]


def test_lower_crl_assessment_payload_preserves_other_concerns_as_context():
    anchors=rubric(bank(),'citizen','short')['anchors']
    engagement=next(a for a in anchors if a['label']=='Critical engagement')
    co_design=next(a for a in anchors if a['label']=='Co-design')
    payload={'profile':'citizen','anchors':anchors,'originals':[
        {'id':'m1','objective':'open_priorities','evidence_mode':'open_or_other',
         'text':'I am concerned about noise near homes.'},
        {'id':'m2','objective':'conditions','evidence_mode':'hypothetical_or_normative',
         'text':'Show a clear medical need, compare road options, publish impact evidence and explain who is responsible.'}]}
    value={'selected_anchor_id':engagement['id'],'boundary_direction':'higher',
        'citations':[{'evidence_id':'m1'}],
        'explanation':'The respondent has concerns but proposes no conditions for the service.',
        'boundary':'Co-design requires proposed conditions, which are not demonstrated in these answers.',
        'material_conflict':False,'evidence_incomplete':False}
    from iam_sra.chat_score import compact_score_request
    payload['dialogue']=[{'id':'turn-1','role':'assistant','text':'What conditions matter to you?','active':True},
        {'id':'turn-2','role':'respondent','text':payload['originals'][1]['text'],'active':True,'in_reply_to':'turn-1'},
        {'id':'turn-3','role':'assistant','text':'Anything else?','active':True},
        {'id':'turn-4','role':'respondent','text':payload['originals'][0]['text'],'active':True,'in_reply_to':'turn-3'}]
    wire=compact_score_request(payload)
    assert [row['role'] for row in wire['dialogue']]==['assistant','respondent','assistant','respondent']
    assert wire['dialogue'][1]['text']==payload['originals'][1]['text']
    assert wire['dialogue'][3]['in_reply_to']=='turn-3'


@pytest.mark.parametrize(('profile','depth','later_goal'),[
    ('citizen','short','opinion'),('organisational','short','planning'),('technical','short','controlled')])
def test_no_concerns_still_receives_fn_topic_menu_after_open_discussion(monkeypatch,profile,depth,later_goal):
    s=_start(monkeypatch,depth);s.profile=profile;s.depth=depth;s.stage='conversation'
    s.context.update({'city':'Madrid','organisation_or_unit':'advisory unit',
        'responsibilities':'advisory remit only','technical_object':'delivery subsystem'})
    _complete_pre_topic_stages(s)
    open_ids={'open_priorities','open_more','different_impacts','requirements_open'}
    for node in s.fn.nodes(profile,depth):
        if node['id'] in open_ids and s.fn.applicable(node,s.concerns):
            s.fn.record(node['id'],'m-none','explored')
    s.fn.facts['topic_scope_closed']=True
    s.objective='open_more'
    s._model_led_route({'message':'Thanks. What else should we discuss?',
        'interpretation':{'action':'advance','next_goal_id':later_goal,'question_purpose':'Continue interview.'}})
    menu_id='priorities' if profile=='technical' else 'suggested_topics'
    menu=s.fn.current(profile,depth,menu_id)
    assert s.objective==menu_id
    assert menu['canonical_question'] in s.messages[-1]['text']
    assert any(line.startswith('• ') for line in s.messages[-1]['text'].splitlines())


def test_benefit_alone_does_not_count_as_a_participant_concern_for_fn_topic_menu(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation';s.objective='open_priorities'
    _complete_pre_topic_stages(s)
    for goal in ('open_priorities','open_more','different_impacts'):
        s.fn.record(goal,'m-benefit','explored')
    s.concerns=[{'topic':'faster deliveries','topic_type':'benefit','evidence_ids':['m-benefit'],
        'kind':'emerging_topic','spontaneously_raised':True}]
    s._model_led_route({'message':'What do you think of the service?',
        'interpretation':{'action':'advance','next_goal_id':'opinion','question_purpose':'Overall opinion.'}})
    assert s.objective=='suggested_topics'


def test_mixed_local_process_request_keeps_answer_and_exposes_no_local_fact(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.context['city']='Madrid'
    s.stage='conversation';s.objective='accountability'
    row=s._user("I would contact the city council, but I don't know which office handles complaints. Could you explain?",True)
    out={'interpretation':{'information_request':'local_process',
        'information_request_quote':'Could you explain?','action':'advance'},'message':'What should a good response provide?'}
    assert s._respond_to_information_need(row['text'],out,row,'accountability')
    assert 'do not have verified information' in s.messages[-1]['text']
    assert row['id']==s.active_evidence()[0]['id']
    assert s.exposures[-1]['prior_knowledge'] is False
    assert 'Madrid' not in s.exposures[-1]['text']


def test_registered_empowerment_anchor_selection_uses_contextual_testimony_not_objective_ids():
    from iam_sra.chat_score import validate_profile_match
    from iam_sra.chat_policy import rubric
    bank_data=bank();anchors=rubric(bank_data,'citizen','short')['anchors']
    empowerment=next(a for a in anchors if a['label']=='Empowerment')
    payload={'anchors':anchors,'originals':[
        {'id':'m1','text':'I would contact the city council if something went wrong.'},
        {'id':'m2','text':"I don't know which office deals with drone complaints."}]}
    value={'selected_anchor_id':empowerment['id'],'boundary_direction':'higher',
        'citations':[{'evidence_id':'m1'}],
        'explanation':'The participant can use an established route to raise concerns.',
        'boundary':'The respondent has not demonstrated sustained participation through established monitoring or feedback activities.',
        'material_conflict':False,'evidence_incomplete':False,'consistency_check':'consistent',
        'consistency_evidence_ids':[]}
    # An unsubstantiated semantic claim is not verified by Python keyword rules;
    # the transcript and all nine registered anchors go to the scorer.
    from iam_sra.chat_score import compact_score_request
    payload['dialogue']=[{'id':'m0','role':'assistant','text':'How would someone raise a concern?','active':True},
        {'id':'m1','role':'respondent','text':payload['originals'][0]['text'],'active':True,'in_reply_to':'m0'},
        {'id':'m2','role':'respondent','text':payload['originals'][1]['text'],'active':True}]
    wire=compact_score_request({**payload,'profile':'citizen','scope':{},'guidance':'','supplied_information':[]})
    assert len(wire['anchors'])==9
    assert [row['text'] for row in wire['dialogue'] if row['role']=='respondent']==[x['text'] for x in payload['originals']]
    assert not any('objective' in row for row in wire['originals'])
    payload['originals']=[{'id':'m1','text':'I know how to use the city complaint form and received a response last year.'}]
    value['citations']=[{'evidence_id':'m1'}]
    assert validate_profile_match(value,payload)['selected_anchor_id']==empowerment['id']


def test_direct_information_requests_are_separated_from_service_conditions():
    from iam_sra.adaptive_interview import direct_information_request,information_need_kinds
    assert direct_information_request('Could you explain how sample deliveries might work?')
    assert direct_information_request('Does Coimbra currently have healthcare drone deliveries?')
    assert 'local_activity' in information_need_kinds('Does Coimbra currently have healthcare drone deliveries?')
    assert not direct_information_request('The city should explain who handles complaints.')
    assert information_need_kinds('The city should explain who handles complaints.')==[]
    assert not direct_information_request('I would require clear information about who receives complaints.')
    delivery='I only know drones are small flying machines. Could you explain how they help with medical deliveries?'
    kinds=information_need_kinds(delivery)
    assert 'delivery_basics' in kinds
    assert 'drone_definition' not in kinds


def test_extracted_information_helpers_answer_requests_without_reclassifying_conditions():
    from iam_sra.fn_information import classify_information_request,select_information_responses
    asked='Could you explain how healthcare drones might deliver blood samples?'
    classified=classify_information_request(asked,goal='healthcare_awareness')
    assert 'sample_delivery_example' in classified['categories']
    explanation=select_information_responses(classified['categories'],goal='healthcare_awareness',
        request_text=classified['request_quote'])
    assert 'clinic' in explanation[0]['text'] and 'laboratory' in explanation[0]['text']
    condition='What information should the city publish about the service?'
    assert not classify_information_request(condition)['categories']


def test_information_helpers_bound_local_claims_and_preserve_exposure_history():
    from iam_sra.fn_information import classify_information_request,select_information_responses
    question='Is this healthcare drone service already operating in Coimbra?'
    classified=classify_information_request(question,goal='healthcare_awareness')
    assert 'local_activity' in classified['categories']
    answer=select_information_responses(classified['categories'],city='Coimbra',
        request_text=classified['request_quote'])[0]['text']
    assert 'do not have verified information' in answer
    assert 'operates in Coimbra' not in answer
    exposures=[{'request_quote':classified['request_quote'],'categories':['local_activity']}]
    assert classify_information_request(question,goal='healthcare_awareness',exposures=exposures)['duplicate']


def test_model_led_and_controller_prompts_are_explicit_and_versioned():
    from iam_sra.chat_client import (FN_SYSTEM,MODEL_LED_FN_SYSTEM,FN_SYSTEM_VERSION,
        MODEL_LED_FN_SYSTEM_VERSION)
    assert 'Python selects the next objective and canonical question' in FN_SYSTEM
    assert 'propose the next objective and question' in MODEL_LED_FN_SYSTEM
    assert 'Python validates' in MODEL_LED_FN_SYSTEM
    assert 'Never calculate CRL, ORL or TRL during an interview turn' in MODEL_LED_FN_SYSTEM
    assert FN_SYSTEM_VERSION != MODEL_LED_FN_SYSTEM_VERSION
    assert 'Python supplies the next canonical question' not in MODEL_LED_FN_SYSTEM


def test_retrieved_explanation_does_not_repeat_a_previously_supplied_drone_definition(monkeypatch):
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context['city']='Coimbra';s.objective='healthcare_awareness'
    definition=('A drone is an aircraft that can fly without a pilot sitting inside it. '
        'Drones can have different sizes and can be used for many different purposes.')
    s.exposures.append({'id':'x1','categories':['drone_definition'],'text':definition,
        'prior_knowledge':False,'newly_supplied_information':True})
    text='No, I had not heard about that. Could you explain how drones help with medical deliveries?'
    row={'id':'m-request','text':text}
    passage={'id':'p1','text':definition+' Healthcare drones could transport medicines, blood, laboratory samples and other medical supplies. '
        'The arrangements depend on the particular service and do not establish that one operates locally.',
        'source':{'status':'registered_retrieval','locator':'FN example'}}
    result={'proposed_action':'provide_information','source_ids':['p1'],
        'interpretation':{'information_request':'delivery_basics',
            'information_request_quote':'Could you explain how drones help with medical deliveries?'}}
    assert s._respond_to_information_need(text,result,row,'healthcare_awareness',{'passages':[passage]})
    answer=s.messages[-1]['text']
    assert 'A drone is an aircraft' not in answer
    assert 'Healthcare drones could transport medicines' in answer
    assert s.exposures[-1]['source_id']=='p1'
    assert s.exposures[-1]['prior_knowledge'] is False


def test_need_to_know_comparison_and_accountability_get_distinct_concise_answers(monkeypatch):
    from iam_sra.adaptive_interview import information_need_kinds
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context['city']='Coimbra';s.objective='evaluation_evidence'
    text=('Maybe they could help if they work well. But I worry about noise and birds. '
        'I need to know how they compare to regular deliveries and who handles issues if they happen.')
    assert 'comparison' in information_need_kinds(text)
    assert 'clarify_current_question' not in information_need_kinds(text)
    assert s._respond_to_information_need(text,None,{'id':'m1','text':text},'evaluation_evidence',{})
    first=s.messages[-1]['text']
    assert 'travel time' in first and 'I do not have verified information' in first
    assert first.count('I do not have verified information')==1
    followup='Who would receive a complaint if a delivery caused a problem?'
    assert s._respond_to_information_need(followup,None,{'id':'m2','text':followup},'accountability',{})
    assert s.messages[-1]['text']=='I still do not have verified details about that local process or service.'
    assert any(event.get('event')=='repeat_explanation_shortened' for event in s.routing_events)


def test_mixed_noise_question_does_not_trigger_unasked_comparison_or_repeat_definition(monkeypatch):
    from iam_sra.adaptive_interview import information_need_kinds,information_request_text
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context['city']='Madrid';s.objective='open_priorities'
    text=("I think about the noise they might make and if they could disturb the birds. "
        "I'm not sure how reliable they would be compared to regular deliveries. "
        "Can you tell me more about the noise levels and how they avoid nesting areas?")
    request=information_request_text(text)
    assert request=='Can you tell me more about the noise levels and how they avoid nesting areas?'
    kinds=information_need_kinds(request)
    assert 'noise_wildlife_evidence' in kinds
    assert 'comparison' not in kinds
    assert s._respond_to_information_need(text,{'interpretation':{
        'information_request':'comparison','information_request_quote':text}},
        {'id':'m1','text':text},'open_priorities',{})
    answer=s.messages[-1]['text']
    assert 'noise measurements' in answer and 'nesting-area protections' in answer
    assert 'travel time' not in answer and 'road delivery' not in answer
    assert s.exposures[-1]['categories']==['noise_wildlife_evidence']


def test_plural_drone_mechanics_request_does_not_return_definition_again(monkeypatch):
    from iam_sra.adaptive_interview import information_need_kinds,information_request_text
    s=_start(monkeypatch);s.profile='citizen';s.depth='short';s.stage='conversation'
    s.context['city']='Madrid';s.objective='healthcare_awareness'
    s.exposures.append({'id':'x1','categories':['drone_definition'],'text':
        'A drone is an aircraft that can fly without a pilot sitting inside it.'})
    text=('I do not know how drones work, or whether noise and bird disturbance are tested before use. Could you explain that?')
    request=information_request_text(text)
    kinds=information_need_kinds(request)
    assert 'drone_mechanics' in kinds
    result={'interpretation':{'information_request':'drone_mechanics','information_request_quote':request}}
    assert s._respond_to_information_need(text,result,{'id':'m2','text':text},'healthcare_awareness',{})
    answer=s.messages[-1]['text']
    assert 'earlier description only established' in answer
    assert 'A drone is an aircraft' not in answer
    assert 'noise measurements' in answer


def test_explicit_multitopic_priority_selection_recovers_grounded_topics():
    from iam_sra.chat_client import _recover_explicit_known_priorities,priority_annotation_needs_clarification
    from iam_sra.adaptive_interview import explicit_priority_commitment
    answer='My priorities are noise, fair access, and clear information.'
    known=[{'topic':'noise'},{'topic':'fair access'},{'topic':'clear information'}]
    assert explicit_priority_commitment(answer)
    selected=_recover_explicit_known_priorities(answer,known)
    assert [row['topic'] for row in selected]==['noise','fair access','clear information']
    result={'interpretation':{'action':'advance','answer_kind':'substantive',
        'coverage':[{'goal':'priorities','status':'explored'}],
        'topics':[],'priority_topics':selected},'_annotation_warnings':[]}
    assert not priority_annotation_needs_clarification({'fn':{'evidence_goal':'priorities'}},result)


def test_single_priority_and_four_explicit_priorities_are_supported():
    from iam_sra.adaptive_interview import explicit_priority_commitment
    from iam_sra.chat_client import _recover_explicit_known_priorities
    assert explicit_priority_commitment('My priority is noise.')
    labels=['noise','fair access','clear information','accountability']
    answer='My priorities are noise, fair access, clear information, and accountability.'
    assert explicit_priority_commitment(answer)
    assert [row['topic'] for row in _recover_explicit_known_priorities(
        answer,[{'topic':label} for label in labels])] == labels


def test_model_led_smoke_gate_rejects_controller_fn_cases():
    import importlib.util
    from pathlib import Path
    spec=importlib.util.spec_from_file_location('smoke_fn_interview',
        Path(__file__).resolve().parents[1]/'scripts/smoke-fn-interview.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    rows=[]
    for case,strategy in [('citizen_short','model_led_fn'),('citizen_extended','model_led_fn'),
                          ('organisational','controller_fn'),('technical','model_led_fn')]:
        rows.append({'case':case,'backend':'vllm','controlled_api_fixture':False,
            'respondent_backend':'existing_qwen_synthetic-vllm','scope':'full_interview',
            'protocol_passed':True,'generation_calls':2,'agent_generation_calls':2,
            'scoring_generation_calls':1,'score_status':'suggested','level':4,
            'score_citation_count':1,'score_boundary_present':True,'failure':None,'failures':[],
            'partial':False,'model_suggestion_unchanged_after_review':True,
            'json_export_succeeded':True,'jsonl_export_succeeded':True,'markdown_export_succeeded':True,
            'thinking_enabled':True,'reasoning_characters':1,'interview_strategy':strategy})
    report={'live_inference':'executed','respondent':'agent','cases':rows}
    assert module.live_scoring_failures(report,thinking=True,strategy='model_led_fn')
    for row in rows:row['interview_strategy']='model_led_fn'
    assert module.live_scoring_failures(report,thinking=True,strategy='model_led_fn')==[]
    one_case={'live_inference':'executed','respondent':'agent','cases':[dict(rows[0],case='citizen_short')]}
    assert module.live_scoring_failures(one_case,thinking=True,strategy='model_led_fn',
        expected_cases={'citizen_short'})==[]
