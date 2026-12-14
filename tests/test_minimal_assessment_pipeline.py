"""Assessment-stage permission and retry regressions for natural transcripts."""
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
    chat.assessment_evidence_review={'status':'completed','profile':'organisational',
        'messages':[{'evidence_id':answer['id'],'disposition':'testimony','modes':['reported']}],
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
