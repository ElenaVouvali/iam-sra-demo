"""Assessment-stage permission and retry regressions for natural transcripts."""
import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.assessment_permissions import SHARED_ENV, STAGE_ENV, PROFILE_SCORING_ENV, required_source_hashes, stage_permissions
from iam_sra.chat_session import ChatSession
from iam_sra.inference import Generation
from indicator_fixtures import bank


class HostedProvider:
    name = 'openai'
    model = 'gpt-test'
    usage_mode = 'synthetic_private'


def test_processing_permissions_are_stage_specific_and_source_hash_bound(monkeypatch):
    chat=ChatSession(bank(),synthetic=True)
    chat.bank['bank_sha256']='b'*64
    chat.profile='organisational'
    provider=HostedProvider()
    for name in (*STAGE_ENV.values(),*SHARED_ENV.values(),'IAM_REMOTE_SCORING_SOURCE_SHA256'):
        monkeypatch.delenv(name,raising=False)
    permissions=stage_permissions(chat,provider)
    assert not permissions['chat_evidence_review']['allowed']
    assert permissions['chat_evidence_review']['required_source_hashes']==[]
    assert not permissions['chat_profile_match']['allowed']
    assert len(permissions['chat_profile_match']['required_source_hashes'])==3
    assert not permissions['fn_indicator_batch']['allowed']

    monkeypatch.setenv(STAGE_ENV['chat_evidence_review'],'1')
    monkeypatch.setenv(STAGE_ENV['chat_profile_match'],'1')
    hashes=required_source_hashes(chat,'chat_profile_match')
    monkeypatch.setenv('IAM_REMOTE_SCORING_SOURCE_SHA256',','.join(hashes))
    permissions=stage_permissions(chat,provider)
    assert permissions['chat_evidence_review']['allowed']
    assert permissions['chat_profile_match']['allowed']
    assert not permissions['fn_indicator_batch']['allowed']

    provider.usage_mode='complimentary_synthetic'
    assert not stage_permissions(chat,provider)['chat_profile_match']['allowed']
    monkeypatch.setenv(SHARED_ENV['chat_evidence_review'],'1')
    monkeypatch.setenv(SHARED_ENV['chat_profile_match'],'1')
    permissions=stage_permissions(chat,provider)
    assert permissions['chat_evidence_review']['allowed']
    assert permissions['chat_profile_match']['allowed']
    assert permissions['chat_profile_match']['provider_data_sharing'] is True


def test_hosted_shaped_provider_can_run_unprofiled_onboarding_without_rubric_lookup(monkeypatch):
    """Exercise the hosted permission path offline before profile selection."""
    import json
    import time
    from iam_sra.api.adapter import ControllerAdapter
    from iam_sra.natural_turn import run_turn

    class ScriptedHostedProvider(HostedProvider):
        def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline, history=()):
            self.calls = getattr(self, 'calls', 0) + 1
            assert schema and 'properties' in schema
            return Generation(json.dumps({'reply': 'Which perspective would you like to use?',
                                          'action': 'continue', 'focus': None}), 10, 8)

    provider=ScriptedHostedProvider()
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    assert chat.profile is None
    clients=ControllerAdapter(provider=provider).clients(chat,time.monotonic()+120)
    assert clients['chat'].remote_permission_for('chat_profile_match') is False
    run_turn(chat,'An organization flying drones',clients['chat'])
    assert provider.calls==1
    assert chat.messages[-1]['text']=='Which perspective would you like to use?'
    assert chat.profile is None and chat.suggestion is None


def test_profile_scoring_approval_is_explicit_and_profile_specific_for_all_scales(monkeypatch):
    provider=HostedProvider()
    variables=[*STAGE_ENV.values(),*PROFILE_SCORING_ENV.values(),'IAM_REMOTE_SCORING_SOURCE_SHA256']
    for name in variables:monkeypatch.delenv(name,raising=False)
    for profile,depth in [('citizen','short'),('citizen','extended'),('organisational','short'),('technical','short')]:
        chat=ChatSession(bank(),depth,synthetic=True);chat.profile=profile
        hashes=required_source_hashes(chat,'chat_profile_match')
        assert len(hashes)==3
        monkeypatch.setenv('IAM_REMOTE_SCORING_SOURCE_SHA256',','.join(hashes))
        assert not stage_permissions(chat,provider)['chat_profile_match']['allowed']
        monkeypatch.setenv(PROFILE_SCORING_ENV[profile],'1')
        permission=stage_permissions(chat,provider)['chat_profile_match']
        assert permission['allowed'] and permission['approval_setting']==PROFILE_SCORING_ENV[profile]
        monkeypatch.delenv(PROFILE_SCORING_ENV[profile])


def test_result_clarification_requires_its_own_approval_and_selected_profile_sources(monkeypatch):
    chat=ChatSession(bank(),depth='extended',synthetic=True)
    chat.profile='citizen'
    provider=HostedProvider()
    for name in (*STAGE_ENV.values(),*PROFILE_SCORING_ENV.values(),
                 *SHARED_ENV.values(),'IAM_REMOTE_SCORING_SOURCE_SHA256'):
        monkeypatch.delenv(name,raising=False)
    hashes=required_source_hashes(chat,'chat_result_clarification')
    monkeypatch.setenv('IAM_REMOTE_SCORING_SOURCE_SHA256',','.join(hashes))
    monkeypatch.setenv(PROFILE_SCORING_ENV['citizen'],'1')
    assert not stage_permissions(chat,provider)['chat_result_clarification']['allowed']
    monkeypatch.setenv(STAGE_ENV['chat_result_clarification'],'1')
    result=stage_permissions(chat,provider)['chat_result_clarification']
    assert result['allowed'] and result['required_source_hashes']==hashes


def test_natural_turn_answers_link_to_actual_prior_interviewer_turns():
    from iam_sra.natural_turn import run_turn

    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.profile='organisational'
    chat._assistant('Welcome.',act='introduction')
    # A legacy pending question is deliberately stale; natural dialogue links
    # must come from the actual preceding interviewer message instead.
    chat.pending_question={'display_id':'m1','answered':False,'objective_id':'legacy'}

    class ScriptedClient:
        last_metrics={'generation_calls':1}
        knowledge_sources={}
        replies=iter([
            {'reply':'What has your organisation approved so far?', 'action':'continue','focus':None},
            {'reply':'Do you mean approval of the requirements, or approval of the implementation plan?', 'action':'clarify','focus':None},
            {'reply':'What work remains before implementation can begin?', 'action':'continue','focus':None},
        ])
        def natural_turn(self, request, corpus):
            return next(self.replies)

    client=ScriptedClient()
    run_turn(chat,'I work for a city mobility authority.',client)
    first_question=chat.messages[-1]
    run_turn(chat,'Yes.',client)
    short_answer=chat.messages[-2]
    clarification=chat.messages[-1]
    run_turn(chat,'The latter.',client)
    second_answer=chat.messages[-2]
    assert short_answer['in_reply_to']==first_question['id']
    assert second_answer['in_reply_to']==clarification['id']
    assert short_answer['in_reply_to']!='m1'
    assert second_answer['in_reply_to']!='m1'


def test_origin_metadata_survives_profile_compaction_and_indicator_projection(monkeypatch):
    from contextlib import nullcontext
    from iam_sra.chat_score import compact_score_request
    from iam_sra.fn_indicator_report import assess_batch
    provenance=['prompted_elaboration','post_information_reasoning']
    payload={'profile':'citizen','scope':{},'anchors':[],'guidance':'',
        'originals':[{'id':'m3','text':'I explained why it matters.',
            'information_exposure_ids':[],'evidence_modes':['reported'],
            'evidence_origins':provenance}],
        'supplied_information':[],'dialogue':[],'exploration_gaps':[]}
    compact=compact_score_request(payload)
    assert 'evidence_origins' in compact['original_columns']
    assert provenance==compact['originals'][0][compact['original_columns'].index('evidence_origins')]

    class Client:
        def inference_lock(self): return nullcontext()
        def _start(self): pass
        def _request(self,http,stage,system,user,schema,validator):
            assert stage=='fn_indicator_batch'
            assert user['evidence'][0]['evidence_origins']==provenance
            assert user['dialogue'][0]['text']=='Can you explain why?'
            return validator({'decisions':[{'indicator_id':'i1','applicability':'undetermined',
                'evidence':[],'reason':'The transcript does not establish applicability.',
                'match':None}]})
    scale={'i1':[]}
    scope={'response_profile':'citizen'}
    evidence=[{'evidence_id':'m3','answer':'I explained why it matters.',
        'evidence_origins':provenance,'active':True,'scope':scope,'evidence_status':'respondent_provided'}]
    result=assess_batch(Client(),[{'id':'i1','definition':'A concern',
        'assessment_criteria':{'citizen':{'text':'A criterion.'}}}],scale,evidence,scope,
        [{'id':'m2','role':'assistant','text':'Can you explain why?','act':'natural_reply'}])
    assert result['i1']['status']=='not_explored'


@pytest.mark.parametrize('depth',['short','extended'])
def test_transcript_review_output_limit_is_bounded_for_both_citizen_depths(depth):
    import json
    from iam_sra.chat_score import ChatScoreClient
    from iam_sra.inference import Generation
    class Capture:
        name='mock';model='synthetic'
        def generate(self,system,prompt,*,schema=None,tools=(),max_tokens,deadline,history=()):
            self.max_tokens=max_tokens
            return Generation(json.dumps({'messages':[],'scope':[]}))
    provider=Capture();client=ChatScoreClient(provider=provider)
    client.bind_session(f'citizen-{depth}',0)
    result=client.review_transcript({'profile':'citizen','depth':depth,'respondent_ids':[],
                                     'transcript':[],'scope_context':{}})
    assert result=={'messages':[],'scope':[],'topic_prompts':[]}
    assert provider.max_tokens==4000


@pytest.mark.parametrize('depth',['short','extended'])
def test_transcript_review_output_limit_is_bounded_for_both_citizen_depths(depth):
    import json
    from iam_sra.chat_score import ChatScoreClient
    from iam_sra.inference import Generation
    class Capture:
        name='mock';model='synthetic'
        def generate(self,system,prompt,*,schema=None,tools=(),max_tokens,deadline,history=()):
            self.max_tokens=max_tokens
            return Generation(json.dumps({'messages':[],'scope':[]}))
    provider=Capture();client=ChatScoreClient(provider=provider)
    client.bind_session(f'citizen-{depth}',0)
    result=client.review_transcript({'profile':'citizen','depth':depth,'respondent_ids':[],
                                     'transcript':[],'scope_context':{}})
    assert result=={'messages':[],'scope':[],'topic_prompts':[]}
    assert provider.max_tokens==4000


def test_hosted_structured_schemas_are_valid_for_each_profile():
    from iam_sra.assessment_evidence import TranscriptReview
    from iam_sra.chat_score import transcript_review_schema, profile_match_schema
    from iam_sra.inference import strict_schema

    def assert_hosted_shape(schema):
        hosted=strict_schema(schema)
        def visit(node):
            if isinstance(node,dict):
                if 'enum' in node:
                    assert node['enum'], 'Hosted structured output cannot contain an empty enum.'
                if node.get('type')=='object':
                    assert node.get('additionalProperties') is False
                    assert set(node.get('required',[]))==set(node.get('properties',{}))
                for value in node.values(): visit(value)
            elif isinstance(node,list):
                for value in node: visit(value)
        visit(hosted)
        return hosted

    ids=['m2','m4']
    for profile in ('citizen','organisational','technical'):
        review=transcript_review_schema({'profile':profile,'respondent_ids':ids})
        hosted_review=assert_hosted_shape(review)
        assert hosted_review['properties']['scope']['items']['properties']['field']['enum']
        anchors=[{'id':f'{profile}-level-1'},{'id':f'{profile}-level-2'}]
        score=profile_match_schema({'anchors':anchors,'originals':[{'id':row,'text':'test'} for row in ids]})
        assert_hosted_shape(score)
        assert score['properties']['selected_anchor_id']['anyOf'][0]['enum']==[row['id'] for row in anchors]


def test_presentation_filtered_none_explanation_is_a_validation_error_not_attribute_error():
    from iam_sra.chat_score import validate_profile_match
    chat=ChatSession(bank(),synthetic=True)
    chat.profile='organisational'
    anchor=chat._rubric()['anchors'][0]
    payload={'anchors':chat._rubric()['anchors'],'originals':[{'id':'m2','text':'The requirements are approved.'}]}
    raw={'selected_anchor_id':anchor['id'],'boundary_direction':'higher',
         'citations':[{'evidence_id':'m2'}],
         'explanation':'The PDF describes this as a readiness capability.',
         'boundary':'The next level requires evidence not established in this interview.',
         'material_conflict':False,'evidence_incomplete':False,'gaps':[]}
    from iam_sra.assessment import AssessmentError
    import pytest
    with pytest.raises(AssessmentError) as exc:
        validate_profile_match(raw,payload)
    assert exc.value.field=='explanation'
    assert exc.value.code=='evidence'


def test_assessment_only_retry_reuses_original_dialogue_and_recovers_after_permission_failure():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.profile='organisational'
    chat.stage='summary'
    chat.context['city']='Madrid'
    chat._assistant('Have requirements been approved and how are implementation decisions handled?',act='natural_reply')
    answer=chat._user('The requirements are approved. Implementation planning is still underway.',
                      True,'answer',evidence_status='candidate_unreviewed')
    respondent_count=len(chat.respondent_messages())

    class PermissionFailure:
        last_metrics={'generation_calls':0}
        def review_transcript(self,payload):
            self.payload=payload
            raise AssessmentError('Transcript review is not authorised.',code='source_permission')

    unavailable=PermissionFailure()
    chat._report(score_client=unavailable,append_completion=False)
    assert chat.suggestion['status']=='unavailable'
    assert chat.suggestion['scoring_outcome']=='assessment_unavailable_source_permission'
    assert chat.stage=='review'
    assert chat.active_evidence()==[]

    class PermittedScorer:
        last_metrics={'generation_calls':1}
        last_diagnostics=[]
        last_settings={'enable_thinking':True}
        last_score_diagnostics={}
        def review_transcript(self,payload):
            self.review_payload=payload
            return {'messages':[{'evidence_id':answer['id'],'disposition':'mixed',
                                 'modes':['reported','hypothetical_or_normative']}],
                    'scope':[
                        {'field':'organisation_or_unit','evidence_ids':[answer['id']]},
                        {'field':'responsibilities','evidence_ids':[answer['id']]}]}
        def match_profile(self,payload):
            self.score_payload=payload
            anchor=next(row for row in payload['anchors'] if row['level']==4)
            return {'selected_anchor_id':anchor['id'],'boundary_direction':'higher',
                    'citations':[{'evidence_id':answer['id']}],
                    'explanation':'The respondent reports approved requirements within the stated remit.',
                    'boundary':'The next level requires more established preparation than is described here.',
                    'material_conflict':False,'evidence_incomplete':False,'gaps':['Implementation planning remains underway.']}

    scorer=PermittedScorer()
    before_ids=[row['id'] for row in chat.respondent_messages()]
    prior_revision=chat.revision
    chat.retry_assessment(score_client=scorer)
    assert chat.suggestion['status']=='suggested'
    assert chat.suggestion['level']==4
    assert chat.suggestion['scoring_outcome']=='validated_score'
    assert chat.suggestion['gaps']==['Implementation planning remains underway.']
    assert chat.context['scope_status']=='respondent_described'
    assert answer['id'] in chat.context['scope_evidence_ids']['responsibilities']
    assert any(row['role']=='interviewer' and row['id']==answer['in_reply_to']
               for row in scorer.review_payload['transcript'])
    assert any(row['role']=='assistant' and row['id']==answer['in_reply_to']
               for row in scorer.score_payload['dialogue'])
    assert [row['id'] for row in chat.respondent_messages()]==before_ids
    assert len(chat.respondent_messages())==respondent_count
    assert chat.revision==prior_revision
    assert chat.initial_results[-1]['reason']=='assessment_only_retry'


def test_scope_and_assessment_unavailable_are_not_reported_as_scientific_insufficiency():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.profile='organisational'
    chat.stage='summary'
    row=chat._user('We have an approved plan.',True,'answer',evidence_status='candidate_unreviewed')

    class NoScope:
        last_metrics={'generation_calls':1}
        def review_transcript(self,payload):
            return {'messages':[{'evidence_id':row['id'],'disposition':'testimony','modes':['reported']}],
                    'scope':[]}
        def match_profile(self,payload):
            raise AssertionError('The profile scorer must not run without scope.')

    chat._report(score_client=NoScope(),append_completion=False)
    assert chat.suggestion['status']=='abstained'
    assert chat.suggestion['scoring_outcome']=='scientific_abstention_scope'


def test_unapproved_indicator_sources_do_not_run_calls_or_suppress_profile_score():
    from iam_sra.fn_indicator_report import run_indicator_report
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.profile='organisational'
    chat.suggestion={'status':'suggested','level':4,'scoring_outcome':'validated_score'}
    class IndicatorClient:
        provider=HostedProvider()
        def remote_permission_for(self,stage):
            assert stage=='fn_indicator_batch'
            return False
    run_indicator_report(chat,IndicatorClient())
    assert len(chat.indicator_results)==15
    assert all(row['status']=='unavailable' and row['reason']=='source_permission'
               for row in chat.indicator_results)
    assert chat.suggestion['status']=='suggested'
    assert chat.suggestion['level']==4


def test_assessment_retry_does_not_reuse_profile_result_after_rubric_hash_changes(monkeypatch):
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.profile='organisational'
    chat.stage='summary'
    chat.context.update({'organisation_or_unit':'City mobility unit',
        'responsibilities':'Plans healthcare logistics','scope_status':'respondent_described'})
    question=chat._assistant('What unit do you represent and what responsibilities does it have?',act='natural_reply')
    answer=chat._user('The city mobility unit plans healthcare logistics.',True,'answer',
                      evidence_status='respondent_provided')
    answer['in_reply_to']=question['id']
    answer['interpretation_status']='assessment_reviewed'
    scale=chat._rubric()
    from iam_sra.assessment_permissions import required_source_hashes
    current_hashes=required_source_hashes(chat,'chat_profile_match')
    from iam_sra.assessment_evidence import POLICY_VERSION
    chat.assessment_evidence_review={'status':'completed','profile':'organisational',
        'policy_version':POLICY_VERSION,
        'messages':[{'evidence_id':answer['id'],'disposition':'testimony','modes':['reported'],
                     'origins':['prompted_elaboration']}],
        'revision':chat.revision}
    chat.suggestion={'status':'suggested','level':4,'anchor_id':'old-anchor',
        'revision':chat.revision,'rubric_version':scale['rubric_version'],
        'assessment_source_hashes':['0'*64]}
    chat.indicator_results=[{'indicator_id':'IAM-NOISE','status':'unavailable'}]

    class Scorer:
        last_metrics={'generation_calls':1,'prompt_tokens':200,'generated_tokens':50}
        last_diagnostics=[]
        last_settings={'enable_thinking':True}
        last_score_diagnostics={}
        calls=0
        def match_profile(self,payload):
            self.calls+=1
            assert payload['originals'][0]['evidence_origins']==['prompted_elaboration']
            anchor=next(row for row in payload['anchors'] if row['level']==4)
            return {'selected_anchor_id':anchor['id'],'boundary_direction':'higher',
                'citations':[{'evidence_id':answer['id']}],
                'explanation':'The unit reports an established responsibility relevant to this scope.',
                'boundary':'The next level requires preparation beyond the responsibility described here.',
                'material_conflict':False,'evidence_incomplete':False,'gaps':[]}

    scorer=Scorer()
    chat.retry_assessment(score_client=scorer)
    assert scorer.calls==1
    assert chat.suggestion['status']=='suggested'
    assert chat.suggestion['assessment_source_hashes']==current_hashes


@pytest.mark.parametrize('reply',['No.','Nothing to add.','No changes.','I meant no changes.'])
def test_summary_review_accepts_clear_no_change_responses_once(reply):
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    calls=[]
    def report(*args,**kwargs):
        calls.append(reply)
        chat.stage='review';chat.review_step='self_assessment'
    chat._report=report
    chat._send(reply,None)
    assert len(calls)==1
    assert chat.messages[-1]['act']=='summary_review'
    assert chat.messages[-1]['evidence_status']=='interaction_only'
    assert chat.stage=='review'
    chat._send(reply,None)
    assert len(calls)==1


def test_summary_correction_is_not_mistaken_for_confirmation():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    calls=[];chat._report=lambda *a,**k:calls.append(True)
    chat._send('No, actually I meant something different about the demonstration.',None)
    assert calls==[]
    assert chat.pending_correction=='clarify'
    assert any(row.get('evidence_status')=='candidate_unreviewed'
               and row.get('act')=='correction' for row in chat.messages)


def test_summary_correction_that_also_asks_a_question_is_preserved():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    calls=[];chat._report=lambda *a,**k:calls.append(True)
    chat._send('Actually, I meant the demonstration already happened. Could you correct that?',None)
    assert calls==[] and chat.pending_correction=='clarify'
    assert any(row.get('evidence_status')=='candidate_unreviewed' and
               row.get('act')=='correction' for row in chat.messages)


@pytest.mark.parametrize('requested_text',[
    'Give me my score.','Show me my result.','Nothing, just give me my score.',
    'I want the score.','What is my readiness level?',
    'No corrections, please continue to the assessment.',
    'I want the score now.','Can I see my result?',
    'Could you give me my score?','Please give me my score now.',
    'I would like to know my CRL.','Can you tell me my readiness level?',
    'I’d like to see my score.',
])
@pytest.mark.parametrize('pending',[False,True])
def test_natural_assessment_requests_proceed_without_becoming_evidence(requested_text,pending):
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    if pending:chat.pending_correction='clarify'
    reports=[]
    chat._report=lambda *args,**kwargs: reports.append(True)
    chat.send(requested_text,None)
    assert reports==[True]
    row=next(m for m in chat.messages if m.get('role')=='respondent')
    assert row['act']=='assessment_request'
    assert row['evidence_status']=='interaction_only'
    assert not chat.active_evidence()


@pytest.mark.parametrize('text',[
    "I don't want the score now.", 'Why not Level 6?',
    'What does Level 3 mean?', 'Which of my answers contributed to my result?',
    'I said “please give me my score” earlier.',
    'Actually, I meant the score should reflect my correction. Please give it now.',
    'I want to discuss the score, not receive it yet.',
])
def test_assessment_request_matcher_rejects_negation_quotes_corrections_and_clarification(text):
    from iam_sra.chat_session import _requests_assessment_result
    assert not _requests_assessment_result(text)


def test_result_request_does_not_discard_unresolved_substantive_correction():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    chat.pending_correction='clarify'
    correction=chat._user('Actually, I meant the demonstration already happened.',True,'correction',
                          evidence_status='candidate_unreviewed')
    calls=[];chat._report=lambda *args,**kwargs:calls.append(True)
    chat.send('Give me my score.',None)
    assert calls==[] and correction['active']
    assert chat.messages[-1]['act']=='correction'


def test_explicit_no_corrections_resolves_tentative_correction_before_assessment():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    chat.pending_correction='clarify'
    correction=chat._user('Actually, I meant the demonstration already happened.',True,'correction',
                          evidence_status='candidate_unreviewed')
    calls=[];chat._report=lambda *args,**kwargs:calls.append(True)
    chat.send('No corrections, please continue to the assessment.',None)
    assert calls==[True] and not correction['active']
    assert correction['text'] in [m['text'] for m in chat.messages]
    assert correction['evidence_status']=='interaction_only'


def test_explicit_assessment_refusal_finishes_without_reporting():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.stage='summary';chat.profile='citizen'
    calls=[];chat._report=lambda *args,**kwargs:calls.append(True)
    chat.send('Please finish here without the assessment.',None)
    assert calls==[] and chat.stage=='ended'
    assert chat.messages[-2]['act']=='assessment_declined'
    assert chat.messages[-2]['evidence_status']=='interaction_only'


def test_natural_termination_phrase_finishes_interview_as_partial():
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True
    chat.profile='citizen';chat.stage='conversation'
    chat.send("Let's finish here.",None)
    assert chat.stage=='assessment_pending' and chat.partial
    assert chat.messages[-1]['act']=='assessment_handoff'
    assert chat.interview_termination_reason=='respondent_finish_partial'
    assert chat.export()['completion']['conversation_completion']=='participant_requested_early_termination'


@pytest.mark.parametrize('profile',['citizen','organisational','technical'])
def test_financial_mode_optional_call_limit_covers_generation_and_profile_assessment(monkeypatch,profile):
    monkeypatch.setenv('IAM_LLM_FINANCIAL_BUDGET_USD','200')
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True
    chat.profile=profile;chat.stage='summary';chat.calls=1000
    assert chat.limits['calls'] is None and chat._call_limit_allows()
    class Turn:
        last_metrics={}
        def turn(self,request):
            from iam_sra.chat_client import ChatClient
            self.last_metrics={'generation_calls':1}
            return {'message':'What matters most to you?','action':'continue','focus':None}
    # The generation guard must accept the disabled cumulative limit.
    generation_request=chat._request('Safety matters.')
    generation_request.update(original_context=[],current_answer_id=None,
                              priority_context=None,omitted_context_ids=[])
    assert chat._generate(Turn(),generation_request)['message']=='What matters most to you?'

    question=chat._assistant('What matters to you?',act='natural_reply')
    chat.objective='open_priorities'
    answer_text={
        'citizen':'Safety matters because people need to trust the service.',
        'organisational':'Our city health unit plans healthcare logistics.',
        'technical':'Our safety subsystem has been tested in a laboratory.'}[profile]
    answer=chat._user(answer_text,True,'answer',
                      evidence_status='respondent_provided')
    answer['in_reply_to']=question['id']
    class Scorer:
        provider=None;last_metrics={'generation_calls':1,'prompt_tokens':20,'generated_tokens':10}
        last_diagnostics=[];last_settings={'enable_thinking':False};last_score_diagnostics={}
        def review_transcript(self,payload):
            scope=[]
            if profile=='organisational':
                chat.context.update(organisation_or_unit='City health unit',responsibilities='Plans healthcare logistics',scope_status='respondent_described')
                scope=[{'field':'organisation_or_unit','evidence_ids':[answer['id']]},
                       {'field':'responsibilities','evidence_ids':[answer['id']]}]
            elif profile=='technical':
                chat.context.update(technical_object='Safety subsystem',object_version='v1',intended_environment='Laboratory',scope_status='respondent_described')
                scope=[{'field':'technical_object','evidence_ids':[answer['id']]},
                       {'field':'object_version','evidence_ids':[answer['id']]},
                       {'field':'intended_environment','evidence_ids':[answer['id']]}]
            return {'messages':[{'evidence_id':answer['id'],'disposition':'testimony',
                                 'modes':['reported'],'origins':['spontaneous']}],
                    'scope':scope,'topic_prompts':[]}
        def match_profile(self,payload):
            anchor=next(a for a in payload['anchors'] if a['level']==5)
            return {'selected_anchor_id':anchor['id'],'boundary_direction':'higher',
                    'citations':[{'evidence_id':answer['id']}],
                    'explanation':'The answer identifies a substantive concern in the participant’s own words.',
                    'boundary':'The next level requires further capability evidence.',
                    'material_conflict':False,'evidence_incomplete':False,'gaps':[]}
    chat._report(score_client=Scorer(),append_completion=False)
    assert chat.suggestion['status']=='suggested'
    assert chat.suggestion['level']==5
    assert chat.suggestion['scoring_outcome']=='validated_score'


def test_indicator_assessment_runs_with_disabled_cumulative_call_limit(monkeypatch):
    from contextlib import nullcontext
    from iam_sra.fn_indicator_report import run_indicator_report
    monkeypatch.setenv('IAM_LLM_FINANCIAL_BUDGET_USD','200')
    chat=ChatSession(bank(),synthetic=True);chat.architecture_v2=True
    chat.profile='citizen';chat.objective='open_priorities';chat.calls=1000
    chat.context['scope_status']='respondent_described'
    q=chat._assistant('What matters to you?',act='natural_reply')
    answer=chat._user('Safety matters because people need to trust the service.',True,'answer',
                      evidence_status='respondent_provided')
    answer['in_reply_to']=q['id']
    answer['interpretation_status']='assessment_reviewed'
    chat.assessment_evidence_review={'messages':[{'evidence_id':answer['id'],'origins':['spontaneous']}],
                                     'status':'completed'}
    class Indicator:
        provider=None;last_metrics={}
        def inference_lock(self):return nullcontext()
        def _start(self):pass
        def _request(self,http,stage,system,payload,schema,validator):
            assert stage=='fn_indicator_batch'
            self.last_metrics={'generation_calls':1}
            return validator({'decisions':[{'indicator_id':item['indicator_id'],
                'applicability':'undetermined','evidence':[],
                'reason':'The synthetic interview does not establish this capability.','match':None}
                for item in payload['indicators']]})
    client=Indicator()
    run_indicator_report(chat,client)
    assert chat.calls>1000
    assert len(chat.indicator_results)==15
    assert all(row['status']=='not_explored' for row in chat.indicator_results)


def test_assessment_question_is_answered_without_selecting_a_level_or_changing_score():
    from copy import deepcopy
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    anchor=next(item for item in chat._rubric()['anchors'] if item['level']==5)
    question=chat._assistant('What did you propose for the service?',act='natural_reply')
    answer=chat._user('The public should review the demonstration and suggest changes.',True,'answer',
                      evidence_status='respondent_provided')
    answer['in_reply_to']=question['id']
    chat.assessment_evidence_review={'messages':[{'evidence_id':answer['id'],
        'origins':['prompted_elaboration']}]}
    chat.suggestion={'status':'suggested','level':5,'anchor':anchor,'anchor_id':anchor['id'],
        'explanation':'Your proposed public review supports this provisional level.',
        'boundary':'The next level requires evidence of actual influence.',
        'gaps':['The conversation did not establish that your input changed a decision.'],
        'citations':[{'evidence_id':answer['id'],'quote':answer['text']}],
        'scoring_outcome':'validated_score'}
    before=deepcopy(chat.suggestion)
    class Scorer:
        provider=None
        def clarify_profile_result(self,payload):
            self.payload=payload
            return 'The result reflects your proposal. The conversation did not establish that it changed a decision.'
    scorer=Scorer()
    chat._fn_review('How did you establish level 3, and why not level 6?',scorer)
    assert chat.messages[-1]['act']=='assessment_clarification'
    assert chat.messages[-2]['act']=='assessment_clarification_request'
    assert chat.messages[-2]['evidence_status']=='interaction_only'
    assert chat.suggestion==before
    assert chat.stage=='review' and chat.review_step=='self_assessment'
    assert not hasattr(scorer,'payload')
    assert answer['text'] in chat.messages[-1]['text']
    assert answer['id'] not in {row['id'] for row in chat.respondent_messages()
                                if row.get('act')=='assessment_clarification_request'}
    chat._fn_review('6',scorer)
    assert chat.participant_review['preferred_level']==6
    assert chat.stage=='review_addition'


def test_result_clarification_includes_linked_testimony_not_selected_as_a_citation():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    anchor=next(item for item in chat._rubric()['anchors'] if item['level']==5)
    cited_q=chat._assistant('What could improve the service?',act='natural_reply')
    cited_a=chat._user('The public should review the demonstration.',True,'answer',evidence_status='respondent_provided')
    cited_a['in_reply_to']=cited_q['id']
    other_q=chat._assistant('What do you understand about possible risks?',act='natural_reply')
    other_a=chat._user('I am not sure what risks might apply.',True,'answer',evidence_status='respondent_provided')
    other_a['in_reply_to']=other_q['id']
    chat.assessment_evidence_review={'messages':[{'evidence_id':cited_a['id'],'origins':['prompted_elaboration']},
        {'evidence_id':other_a['id'],'origins':['uncertain_origin']}]}
    chat.suggestion={'status':'suggested','level':5,'anchor':anchor,'explanation':'A public review proposal supports this result.',
        'boundary':'The next level requires actual influence.','gaps':['Understanding of specific risks was not established.'],
        'citations':[{'evidence_id':cited_a['id'],'quote':cited_a['text']}]}
    class Scorer:
        provider=None
        def clarify_profile_result(self,payload):
            self.payload=payload
            return 'Your question about risks was not established by the selected result evidence.'
    scorer=Scorer();before=dict(chat.suggestion)
    chat._fn_review('How did the interpretation account for my earlier description?',scorer)
    transcript=scorer.payload['transcript']
    assert any(row.get('id')==other_a['id'] and row.get('text')==other_a['text'] for row in transcript)
    assert any(row.get('id')==other_q['id'] and row.get('text')==other_q['text'] for row in transcript)
    assert chat.suggestion==before and chat.calls==0


def test_result_clarification_has_a_grounded_local_fallback_when_inference_is_unavailable():
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True;chat.profile='citizen';chat.stage='review';chat.review_step='self_assessment'
    chat.suggestion={'status':'suggested','level':5,'explanation':'Your proposed public review supports this provisional level.',
        'gaps':['The conversation did not establish that your input changed a decision.']}
    before=dict(chat.suggestion)
    chat._fn_review('Why was this level suggested?',None)
    assert chat.messages[-1]['act']=='assessment_clarification'
    assert 'did not establish that your input changed a decision' in chat.messages[-1]['text']
    assert chat.suggestion==before
    assert chat.stage=='review' and chat.review_step=='self_assessment'
