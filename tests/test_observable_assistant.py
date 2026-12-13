"""Synthetic execution boundaries; real detector checks are marked separately."""
import json
from uuid import uuid4
import pytest
from test_natural_conversation import session, response
from iam_sra.chat_client import ChatClient
from iam_sra.inference import MockProvider

@pytest.fixture
def debug(monkeypatch):
    monkeypatch.setenv('IAM_CHAT_ENV','development')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_ENABLED','1')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_DETAIL','full_synthetic')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_TOKEN','synthetic-developer-credential-32-characters')


def test_trace_observes_one_actual_call_and_separate_outbound_context(debug):
    s=session()
    client=ChatClient(provider=MockProvider(lambda *_:response('It depends on the route and load.')))
    s.send('Would drones use less energy?',client)
    t=s.execution_turns[-1]
    assert t['counters']['model_generations']==1
    assert [e['stage'] for e in t['events']].count('provider.request')==1
    assert any(e['stage']=='verify' and e['outcome']=='not_run' for e in t['events'])
    for key in ('context.build','prompt.build','interpretation','state.commit','reply'):
        assert any(e['stage']==key and e['content_status']=='screened' for e in t['events']),key
    assert 'execution_turns' not in s.view() and 'execution_turns' not in s.export()


def test_disabled_trace_does_not_collect_prompts(monkeypatch):
    monkeypatch.delenv('IAM_CHAT_DEV_TRACE_ENABLED',raising=False)
    s=session();s.send('Hello.',ChatClient(provider=MockProvider(lambda *_:response('Hello.'))))
    assert not getattr(s,'execution_turns',[])


def test_trace_metadata_mode_never_collects_content(debug,monkeypatch):
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_DETAIL','metadata')
    s=session();s.send('Noise worries me.',ChatClient(provider=MockProvider(lambda *_:response('Thank you.'))))
    assert all(not e['data'] for e in s.execution_turns[-1]['events'])


def test_trace_failure_does_not_claim_success(debug):
    s=session()
    s.send('Could you clarify?',ChatClient(provider=MockProvider()))
    t=s.execution_turns[-1]
    assert any(e['stage']=='provider.response' and e['outcome']=='failed' for e in t['events'])
    assert t['counters']['model_generations']==1


def test_offline_replay_does_not_call_provider_or_mutate_session(debug):
    from copy import deepcopy
    from iam_sra.execution_trace import replay
    s=session();s.send('What is a drone?',ChatClient(provider=MockProvider(lambda *_:response('An aircraft without a pilot inside.'))))
    before=deepcopy(s.messages)
    r=replay(s.execution_turns[-1])
    assert r['network_calls']==0 and r['status']=='passed'
    assert s.messages==before


def test_clarification_is_not_evidence_and_pending_question_survives(debug):
    s=session();s._assistant('What concerns would you like to discuss?',s.objective)
    q=s.pending_question.copy()
    client=ChatClient(provider=MockProvider(lambda *_:response('I mean the issues that matter to you.',action='clarify',message_intent='interaction_only')))
    s.send('What do you mean?',client)
    assert s.pending_question==q
    assert not s.active_evidence()
    def answer(_s,payload,_schema):
        request=json.loads(payload)
        assert request['last_question']==q['text']
        return response('Thank you.',message_intent='substantive')
    s.send('Noise at night.',ChatClient(provider=MockProvider(answer)))
    assert s.active_evidence()[-1]['in_reply_to']==q['display_id']


def test_repaired_mixed_answer_remains_active_evidence(debug):
    from test_iam_sraa_refinement import test_transition_repair_keeps_original_visible_explanation_exposure
    # Same fixture plus evidence-status assertion on the active path.
    s=session();text='Noise worries me. Who handles complaints?'
    def script(_s,payload,_schema):
        r=json.loads(payload)
        if 'rejected_transition' in r:return response('I cannot verify a local complaint body.')
        return response('I cannot verify a local complaint body.',action='ask',next_goal_id='routine_operation',
            coverage=[{'goal':'open_priorities','evidence_id':r['current_answer_id'],'quote':'Noise worries me.',
                       'status':'explored','answer_kind':'substantive'}],information_exposures=[{
                'text':'I cannot verify a local complaint body.','category':'accountability','request_span':[17,len(text)],'source_ids':[]}])
    s.send(text,ChatClient(provider=MockProvider(script)))
    assert s.active_evidence()[-1]['text']==text and s.exposures
    assert s.metrics[-1]['generation_calls']==2


def test_semantic_rejection_retains_original_without_inventing_participation(debug,monkeypatch):
    monkeypatch.setenv('IAM_SEMANTIC_VERIFY_MODE','critical')
    s=session()
    s.fn.record('opportunity',None,'explored','yes')
    def script(_s,payload,schema):
        r=json.loads(payload)
        if 'checks' in schema['properties']:
            return {'checks':[{'reference':i['reference'],'verdict':'contradicted',
                              'rationale':'The original explicitly denies participation.'} for i in r['claims']]}
        return response('Thank you.',coverage=[{'goal':'participation','evidence_id':r['current_answer_id'],
              'quote':'I never participated.', 'status':'explored','answer_kind':'substantive','evidence_kind':'reported_action'}])
    s.send('I never participated.',ChatClient(provider=MockProvider(script)))
    assert s.fn.coverage['participation']['status']=='unresolved'
    assert s.messages[-2]['text']=='I never participated.'
    assert any(e['stage']=='verify' and e['outcome']=='passed' for e in s.execution_turns[-1]['events'])


def test_verifier_unavailable_does_not_accept_critical_support(monkeypatch):
    monkeypatch.setenv('IAM_SEMANTIC_VERIFY_MODE','critical')
    from iam_sra.semantic_verification import verify_turn
    s=session();row=s._user('I would attend if invited.')
    client=ChatClient(provider=MockProvider());client._start();client.knowledge_sources={}
    value=response('Thank you.',coverage=[{'goal':'participation','evidence_id':row['id'],
        'quote':row['text'],'status':'explored','answer_kind':'substantive','evidence_kind':'reported_action'}])
    checked=verify_turn(client,s._request(row['text']),value,s)
    assert not checked['coverage'] and s.fn.coverage['participation']['status']=='unresolved'


def test_scope_comes_from_session_unless_other_city_is_explicit(monkeypatch,tmp_path):
    from test_natural_conversation import shareable
    from iam_sra.knowledge_tool import search_tool
    shareable(monkeypatch,tmp_path)
    a={'query':'medical delivery discussion plans','city':'Coimbra'}
    wrong=search_tool(None,a,remote=True,shared=True,trusted_scope={'city':'Madrid'},original_question='What is planned here?')
    assert not wrong['passages']
    explicit=search_tool(None,a,remote=True,shared=True,trusted_scope={'city':'Madrid'},original_question='What is planned in Coimbra?')
    assert explicit['passages']


def test_generic_project_match_cannot_answer_a_specific_missing_topic(monkeypatch,tmp_path):
    from test_natural_conversation import shareable
    from iam_sra.knowledge_tool import search_tool
    shareable(monkeypatch,tmp_path)
    result=search_tool(None,{'query':'medical delivery cybersecurity hacking'},remote=True,shared=True)
    assert result['status']=='no_relevant_source' and not result['passages']


def test_developer_auth_requires_owner_and_flags_and_notes_are_separate(debug,tmp_path):
    from test_architecture_records import new_service,application,wait_jobs
    from test_api_integration import Browser
    manager=new_service(tmp_path)
    try:
        app=application(manager);b=Browser(app);b.new({'mode':'chat'})
        b.act('chat_message',{'text':'I am a citizen.'});b.act('chat_message',{'text':'Coimbra'})
        b.act('chat_message',{'text':'No.'})
        sid=b.view['id'];url=f'/v1/dev/sessions/{sid}/trace'
        assert b.client.get(url).status_code==403
        h={'Authorization':'Bearer synthetic-developer-credential-32-characters'}
        good=b.client.get(url,headers=h)
        assert good.status_code==200
        trace=good.json['trace'];assert trace['turns']
        stranger=app.test_client()
        assert stranger.get(url,headers=h).status_code==403
        other=Browser(app)
        assert other.client.get(url,headers=h).status_code==404
        assert 'execution_turns' not in b.client.get(f'/v1/sessions/{sid}').json['session']['chat']
        caps=b.client.get('/v1/capabilities').json
        before=manager.records[sid].engine.active_evidence().copy()
        note={'request_id':str(uuid4()),'turn_id':trace['turns'][-1]['turn_id'],'category':'unknown','text':'Review this wording.','expected':'A clearer explanation.'}
        headers={**h,'X-CSRF-Token':caps['csrf_token']}
        assert b.client.post(f'/v1/dev/sessions/{sid}/notes',json=note,headers=headers).status_code==200
        assert manager.records[sid].engine.active_evidence()==before
        assert b.client.post(f'/v1/dev/sessions/{sid}/replay',json={'turn_id':note['turn_id']},headers=headers).json['replay']['network_calls']==0
    finally:manager.close()


@pytest.mark.presidio_live
def test_real_privacy_can_capture_permitted_prompt_without_reasoning(debug):
    s=session()
    s.send('Could you explain the current question?',ChatClient(provider=MockProvider(lambda *_:response('You can tell me which issues matter to you.',action='clarify',message_intent='interaction_only'))))
    t=s.execution_turns[-1]
    stages=[e['stage'] for e in t['events'] if e['content_status']=='withheld_privacy']
    assert 'prompt.build' not in stages,stages
    prompt=next(e['data'] for e in t['events'] if e['stage']=='prompt.build')
    assert prompt['system'] and prompt['user']


def test_rejected_input_is_not_retained_in_trace(debug):
    from iam_sra.privacy import PrivacyError
    s=session()
    with pytest.raises(PrivacyError):s.send('Email: someone@example.invalid',ChatClient(provider=MockProvider()))
    assert 'someone@example.invalid' not in json.dumps(s.execution_turns)


def test_trace_screening_receipt_cannot_hide_modified_private_content(debug):
    from iam_sra.execution_trace import screen_artifact
    from iam_sra.privacy import PrivacyError
    s=session();data={'reply':'A general explanation.'}
    screen_artifact(data,s)
    screen_artifact(data,s)
    with pytest.raises(PrivacyError):screen_artifact({'reply':'Email someone@example.invalid'},s)


def test_onboarding_help_uses_model_without_selecting_profile(debug):
    from indicator_fixtures import bank
    from iam_sra.chat_session import ChatSession
    s=ChatSession(bank(),synthetic=True);s.architecture_v2=True
    s.send('Why do you need my perspective?',ChatClient(provider=MockProvider(lambda *_:response(
        'It helps me understand whether to discuss your own views, responsibilities or technical work.',message_intent='interaction_only'))))
    assert s.profile is None and not s.active_evidence()


def test_admin_commands_are_anchored_and_accept_polite_punctuation():
    from iam_sra.chat_session import direct_intent
    assert direct_intent('Can we take a break?')=='pause'
    assert direct_intent('Please stop!')=='stop'
    assert direct_intent('I do not want to stop.') is None
    assert direct_intent('The word "stop" is confusing.') is None


def test_project_claim_without_tool_sources_is_withheld_without_extra_call(debug,monkeypatch):
    monkeypatch.setenv('IAM_SEMANTIC_VERIFY_MODE','critical')
    s=session();answer='Is a healthcare drone service operating here?'
    text='A healthcare drone service is operating here.'
    provider=MockProvider(lambda *_:response(text,message_intent='interaction_only',information_exposures=[{
        'text':text,'category':'local_activity','claim_scope':'local','request_span':[0,len(answer)],'source_ids':[]}]))
    client=ChatClient(provider=provider);s.send(answer,client)
    assert s.messages[-1]['text']!=text and 'cannot verify' in s.messages[-1]['text']
    assert client.last_metrics['generation_calls']==1 and not s.exposures


def test_valid_source_id_does_not_make_an_unsupported_claim_valid(debug,monkeypatch):
    monkeypatch.setenv('IAM_SEMANTIC_VERIFY_MODE','critical')
    from iam_sra.semantic_verification import verify_turn
    s=session();row=s._user('Is the project operating?')
    c=ChatClient(provider=MockProvider(lambda _s,p,_schema:{'checks':[{
        'reference':item['reference'],'verdict':'contradicted','rationale':'The source describes a plan, not an operating service.'} for item in json.loads(p)['claims']]}))
    c._start();c.knowledge_sources={'plan':{'id':'plan','text':'This fictional service is proposed, not operating.','source':{'source_status':'fictional_plan'}}}
    proposed=response('The service is operating.',information_exposures=[{'text':'The service is operating.','category':'local_activity',
        'claim_scope':'local','request_span':[0,len(row['text'])],'source_ids':['plan']}])
    proposed['scope_disposition']=None
    checked=verify_turn(c,s._request(row['text']),proposed,s)
    assert 'cannot verify' in checked['reply'] and not checked['information_exposures']
