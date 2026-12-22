"""Regressions for the minimal natural-turn contract and retained safeguards."""
from copy import deepcopy
from hashlib import sha256
import json
import time

import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.chat_client import ChatClient
from iam_sra.chat_session import ChatSession
from iam_sra.conversation_client import ConversationClient
from iam_sra.inference import Generation, HostedProvider, MockProvider, UsageBudget
from iam_sra.knowledge_tool import search_tool
from iam_sra.natural_turn import NaturalTurn, validate_turn
from indicator_fixtures import bank


def session(profile='citizen'):
    chat = ChatSession(bank(), synthetic=True)
    chat.architecture_v2 = True
    chat.fn.strategy = 'model_led_fn'
    chat.profile = profile
    chat.context['city'] = 'Coimbra'
    chat.objective = {'citizen':'open_priorities', 'organisational':'remit',
                      'technical':'expertise'}[profile]
    return chat


def wire(reply='Thanks. What matters most to you?', **changes):
    return {'reply': reply, 'action': 'continue', 'focus': None, **changes}


def response(reply='Thanks. What matters most to you?', **changes):
    """Backward-compatible test helper that emits only the new wire contract."""
    aliases={'respond':'continue','ask':'continue','advance':'continue','conclude':'finish'}
    action=changes.pop('action','continue')
    focus=changes.pop('focus',None)
    return wire(reply,action=aliases.get(action,action),focus=focus)


def test_contract_is_only_reply_action_and_optional_broad_focus():
    assert set(NaturalTurn.model_json_schema()['properties']) == {'reply', 'action', 'focus', 'context_update'}
    with pytest.raises(Exception):
        NaturalTurn.model_validate({'reply':'Thanks.', 'action':'continue', 'coverage':[]})


def test_unsupported_focus_is_ignored_without_discarding_safe_reply():
    request={'profile':'citizen','depth':'short'}
    result=validate_turn(wire('I understand. What would matter to you?',focus='not-a-registered-stage'),request)
    assert result == {'reply':'I understand. What would matter to you?', 'action':'continue', 'focus':None, 'context_update':None}


@pytest.mark.parametrize('profile', ['citizen','organisational','technical'])
def test_one_natural_turn_preserves_original_answer_without_accepting_evidence(profile):
    observed=[]
    def respond(system,prompt,schema):
        payload=json.loads(prompt)
        observed.append((system,payload,schema))
        return wire('Could you tell me a little more about that?')
    chat=session(profile)
    original='An organization flying drones' if profile=='organisational' else 'I am unsure about this.'
    before=len(chat.fn.coverage)
    chat.send(original,ChatClient(provider=MockProvider(respond)))
    assert len(observed)==1
    system,payload,schema=observed[0]
    assert set(schema['properties'])=={'reply','action','focus','context_update'}
    assert payload['profile']==profile and payload['city_or_area']=='Coimbra'
    assert original in [row['content'] for row in payload['conversation']]
    respondent=next(row for row in chat.respondent_messages() if row['text']==original)
    assert respondent['evidence_status']=='candidate_unreviewed'
    assert chat.active_evidence()==[]
    assert len(chat.fn.coverage)==before
    assert chat.messages[-1]['text']=='Could you tell me a little more about that?'
    assert chat.calls==1
    assert 'do not score during ordinary conversation' in system.lower()


def test_clarification_uncertainty_topic_change_and_mixed_question_are_natural_turns():
    prompts=iter([
        'I mean whether you have encountered these services before. There is no right answer.',
        'That uncertainty is useful context. What would you want to understand before forming a view?',
        'Noise and access both matter to you. I cannot verify who would handle a local complaint. What response would you expect?',
    ])
    chat=session()
    client=ChatClient(provider=MockProvider(lambda *_: wire(next(prompts),action='clarify')))
    for text in ('What do you mean by the question?', 'I do not know.',
                 'Noise worries me, and who would handle a complaint?'):
        chat.send(text,client)
    answers=[row['text'] for row in chat.respondent_messages()]
    assert answers==['What do you mean by the question?','I do not know.',
                     'Noise worries me, and who would handle a complaint?']
    assert len({row['id'] for row in chat.respondent_messages()})==3
    assert chat.fn.coverage=={}
    assert chat.calls==3
    assert chat.messages[-1]['text'].startswith('Noise and access')


def test_retrieval_is_optional_source_permission_filtered_and_provenanced(monkeypatch,tmp_path):
    passage={'id':'synthetic-plan','text':'A fictional plan includes a discussion about medical deliveries.',
             'search_text':'fictional medical delivery discussion plan','city':'Coimbra',
             'source':{'document':'fictional-background','sha256':'a'*64,'locator':'paragraph 1',
                       'version':'fictional-v1','source_status':'fictional_plan'},
             'permitted_use':['citizen_explanation'],'remote_processing_allowed':True,
             'data_sharing_allowed':True}
    path=tmp_path/'knowledge.json'
    path.write_text(json.dumps({'schema_version':'iam-shareable-knowledge-1','passages':[passage]}))
    monkeypatch.setenv('IAM_SHAREABLE_KNOWLEDGE_FILE',str(path))
    monkeypatch.setenv('IAM_SHAREABLE_KNOWLEDGE_SHA256',sha256(path.read_bytes()).hexdigest())
    seen=[]
    def respond(system,prompt,schema):
        seen.append((system,prompt))
        if len(seen)==1:
            return Generation('',tool_calls=({'id':'lookup','name':'search_iamcc_knowledge',
                'arguments':{'query':'medical delivery discussion plans','city':'Coimbra'}},),
                continuation=({'type':'function_call','call_id':'lookup','name':'search_iamcc_knowledge','arguments':'{}'},))
        # The continuation is intentionally passed separately from the original
        # prompt; source content must not be copied into the provider system text.
        return wire('The fictional project describes a planned discussion, not an operating service.')
    chat=session()
    chat.send('What is planned in Coimbra?',ChatClient(provider=MockProvider(respond)))
    assert len(seen)==2 and chat.calls==2
    assert chat.metrics[-1]['retrieval_calls']==1
    assert chat.exposures[-1]['source']['source_status']=='fictional_plan'
    assert chat.exposures[-1]['prior_knowledge'] is False


def test_unclassified_model_reply_stays_in_transcript_without_false_exposure():
    chat=session()
    client=ChatClient(provider=MockProvider(lambda *_:wire(
        'That is a useful question. What matters most to you about it?')))
    chat.send('I have a question about the service.',client)
    assistant=next(row for row in reversed(chat.messages) if row['role']=='assistant')
    assert assistant['model_generated'] is True
    assert assistant['text'].startswith('That is a useful question.')
    assert chat.exposures==[]


def test_private_sources_are_not_returned_to_remote_retrieval(monkeypatch):
    monkeypatch.delenv('IAM_SHAREABLE_KNOWLEDGE_FILE',raising=False)
    from iam_sra.conversation_corpus import load_corpus
    result=search_tool(load_corpus(),{'query':'medical delivery noise'},remote=True,shared=True)
    assert result['passages']==[]
    assert result['status']=='no_authorised_source'


def test_lookup_rejects_untrusted_file_arguments():
    with pytest.raises(ValueError):
        search_tool(None,{'query':'medical delivery','filename':'/etc/passwd'},remote=True,shared=True)


def test_hosted_structured_turn_uses_minimal_schema_and_no_legacy_annotations():
    from types import SimpleNamespace as NS
    captured=[]
    def create(**kwargs):
        captured.append(kwargs)
        usage=NS(input_tokens=10,output_tokens=8)
        content=json.dumps(wire('I cannot verify a local service.'))
        return NS(status='completed',usage=usage,output_text=content,output=[])
    sdk=NS(responses=NS(create=create))
    sdk.with_options=lambda **_:sdk
    # The policy prompt grew to include explicit spontaneous-first instructions.
    # Keep the mock ceiling above the serialized request size; this is not a
    # change to runtime provider budgets.
    provider=HostedProvider('openai','fixture-model',sdk,UsageBudget(10,20000,20000))
    client=ConversationClient(provider=provider)
    result=client.natural_turn({'profile':'citizen','depth':'short','scope':{'city':'Coimbra'},
                                'conversation':[{'role':'user','content':'Does this service operate here?'}]})
    assert set(captured[0]['text']['format']['schema']['properties'])=={'reply','action','focus','context_update'}
    assert result['reply']=='I cannot verify a local service.'


def test_model_led_perspective_and_lowercase_city_commit_with_grounded_original():
    chat=ChatSession(bank(),synthetic=True); chat.architecture_v2=True; chat.fn.strategy='model_led_fn'
    text='Vorrei rispondere come cittadina, vivo a milano.'
    update={'perspective':'citizen','perspective_quote':'come cittadina','perspective_explicit':True,
            'city':'milano','city_quote':'vivo a milano','city_withheld':False}
    client=ChatClient(provider=MockProvider(lambda *_:wire('Grazie. Quali aspetti ti interessano?',context_update=update)))
    chat.send(text,client)
    row=next(m for m in chat.respondent_messages() if m['text']==text)
    assert chat.profile=='citizen' and chat.context['city']=='milano'
    assert chat.context['city_status']=='unverified'
    assert row['context_fields']==['perspective','city'] and row['context_update_quote']=='vivo a milano'
    assert row['evidence_status']=='candidate_unreviewed'
    assert chat.calls==1
    assert chat.fn.coverage['citizen_duration']['status']=='not_applicable'
    assert chat.depth_selection['provenance']=='application_default_no_prompt'


def test_scripted_mock_provider_proposes_explicit_profile_context_for_playground():
    from iam_sra.mock_interviewer import demo_response
    payload={'profile':None,'conversation':[{'role':'assistant','content':'Which perspective?'} ,
        {'role':'user','content':'I am a citizen.'}]}
    result=demo_response('',json.dumps(payload),NaturalTurn.model_json_schema())
    assert result['context_update']=={'perspective':'citizen','perspective_quote':'I am a citizen.',
        'perspective_explicit':True,'city':None,'city_quote':None,'city_withheld':False}
    assert 'city or broad area' in result['reply']


def test_ambiguous_or_unsupported_perspective_proposal_keeps_profile_unresolved_and_answer():
    chat=ChatSession(bank(),synthetic=True); chat.architecture_v2=True; chat.fn.strategy='model_led_fn'
    text='I work with a drone company, but I have not chosen whose perspective to give.'
    update={'perspective':'technical','perspective_quote':'I work with a drone company','perspective_explicit':False}
    chat.send(text,ChatClient(provider=MockProvider(lambda *_:wire('Would you like to answer personally, for an organisation, or about a technology?',context_update=update))))
    row=next(m for m in chat.respondent_messages() if m['text']==text)
    assert chat.profile is None and row['evidence_status']=='candidate_unreviewed'
    assert chat.assessment_evidence_review is None and chat.suggestion is None


def test_withheld_location_and_early_stop_do_not_create_scientific_assessment():
    chat=ChatSession(bank(),synthetic=True); chat.architecture_v2=True; chat.fn.strategy='model_led_fn'
    update={'perspective':'citizen','perspective_quote':'answer for myself','perspective_explicit':True,
            'city_quote':'I prefer not to say','city_withheld':True}
    chat.send('I will answer for myself. I prefer not to say.',ChatClient(provider=MockProvider(lambda *_:wire('That is completely fine.',context_update=update))))
    assert chat.context['city_status']=='withheld'
    unresolved=ChatSession(bank(),synthetic=True); unresolved.architecture_v2=True
    unresolved.send('stop',ChatClient(provider=MockProvider(lambda *_:pytest.fail('stop must not call model'))))
    assert unresolved.stage=='ended' and unresolved.suggestion is None
    assert unresolved.stop_reason=='respondent_finish_partial'


def test_versioned_roadmap_stage_reaches_actual_interviewer_context_for_its_profile_only():
    from iam_sra.methodology_studio import default_config
    observed=[]
    def respond(system, prompt, schema):
        observed.append(json.loads(prompt))
        return wire('Thank you. What would you like to add?')
    client=ConversationClient(provider=MockProvider(respond))
    cfg=default_config()
    cfg['roadmaps']['citizen']['stages'][1]['purpose']='Edited citizen recognition boundary.'
    client.methodology_config=cfg
    for profile in ('citizen','organisational','technical'):
        client.natural_turn({'profile':profile,'depth':'short','scope':{},
            'conversation':[{'role':'user','content':'I want to discuss this from my perspective.'}]})
    citizen=observed[0]['guide']['roadmap']
    assert citizen[1]['purpose']=='Edited citizen recognition boundary.'
    assert observed[0]['guide']['roadmap_id']=='citizen'
    assert observed[0]['guide']['roadmap_application']=='applied'
    assert all(row['purpose']!='Edited citizen recognition boundary.' for payload in observed[1:]
               for row in payload['guide']['roadmap'])


def test_reordered_roadmap_stages_change_the_order_supplied_to_interviewer():
    from iam_sra.methodology_studio import default_config
    observed=[]
    client=ConversationClient(provider=MockProvider(lambda system,prompt,schema:(observed.append(json.loads(prompt)) or wire())))
    cfg=default_config(); stages=cfg['roadmaps']['citizen']['stages']
    stages[1],stages[2]=stages[2],stages[1]
    client.methodology_config=cfg
    client.natural_turn({'profile':'citizen','depth':'short','scope':{},
        'conversation':[{'role':'user','content':'A fictional test response.'}]})
    ids=observed[0]['guide']['roadmap_stage_ids']
    assert ids[1:3]==[stages[1]['id'],stages[2]['id']]


def test_three_profile_roadmaps_and_both_citizen_depths_reach_the_same_guide():
    from iam_sra.methodology_studio import default_config
    observed=[]
    client=ConversationClient(provider=MockProvider(lambda system,prompt,schema:(observed.append(json.loads(prompt)) or wire())))
    cfg=default_config()
    cfg['roadmaps']['citizen']['stages'][1]['purpose']='Shared citizen recognition guidance.'
    cfg['roadmaps']['organisational']['stages'][1]['purpose']='Organisation only.'
    client.methodology_config=cfg
    variants=(('citizen','short'),('citizen','extended'),('organisational','short'),('technical','short'))
    for profile,depth in variants:
        client.natural_turn({'profile':profile,'depth':depth,'scope':{},
            'conversation':[{'role':'user','content':'A fictional test response.'}]})
    citizen_short, citizen_extended = (payload['guide'] for payload in observed[:2])
    assert citizen_short['roadmap_id'] == citizen_extended['roadmap_id'] == 'citizen'
    assert citizen_short['roadmap'] == citizen_extended['roadmap']
    assert citizen_short['depth'] == 'short' and citizen_extended['depth'] == 'extended'
    assert '20-minute' in citizen_short['depth_guidance']
    assert '35-minute' in citizen_extended['depth_guidance']
    assert citizen_short['depth_guidance'] != citizen_extended['depth_guidance']
    assert observed[2]['guide']['roadmap'][1]['purpose'] == 'Organisation only.'
    assert all(row['purpose'] != 'Shared citizen recognition guidance.' for row in observed[2]['guide']['roadmap'])
    assert all(row['purpose'] != 'Organisation only.' for row in observed[3]['guide']['roadmap'])


def test_duration_depth_does_not_change_registered_scoring_inputs():
    from iam_sra.chat_policy import rubric
    from iam_sra.fn_interview import methodological_guide
    from iam_sra.methodology_studio import default_config
    bank = {'generic_scales': {'CRL': [], 'ORL': [], 'TRL': []}, 'source': {}}
    short_before = rubric(bank, 'citizen', 'short')['anchors']
    extended_before = rubric(bank, 'citizen', 'extended')['anchors']
    guide_short = methodological_guide('citizen', 'short', roadmaps=default_config()['roadmaps'])
    guide_extended = methodological_guide('citizen', 'extended', roadmaps=default_config()['roadmaps'])
    assert guide_short['roadmap'] == guide_extended['roadmap']
    assert guide_short['depth_guidance'] != guide_extended['depth_guidance']
    assert rubric(bank, 'citizen', 'short')['anchors'] == short_before
    assert rubric(bank, 'citizen', 'extended')['anchors'] == extended_before


def test_external_provider_roadmap_permission_comes_from_operator_scope_not_draft_flags(monkeypatch):
    from types import SimpleNamespace as NS
    from iam_sra.methodology_studio import default_config
    captured=[]
    def generate(system,prompt,**kwargs):
        captured.append(json.loads(prompt))
        return Generation(json.dumps(wire('I hear you. What would you like to explore?')))
    provider=NS(name='openai',model='fixture-model',generate=generate)
    client=ConversationClient(provider=provider)
    cfg=default_config(); cfg['roadmaps']['citizen']['stages'][1]['purpose']='Do not send without approval.'
    client.methodology_config=cfg
    request={'profile':'citizen','depth':'short','scope':{},'conversation':[{'role':'user','content':'A fictional test response.'}]}
    client.natural_turn(request)
    assert all(row['purpose']!='Do not send without approval.' for row in captured[0]['guide']['roadmap'])
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED','1')
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED_PROFILES','citizen')
    client.natural_turn(request)
    assert captured[1]['guide']['roadmap'][1]['purpose']=='Do not send without approval.'
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED_PROFILES','technical')
    client.natural_turn({**request,'profile':'organisational'})
    assert all(row['purpose']!='Do not send without approval.' for row in captured[2]['guide']['roadmap'])


def test_authorised_operator_scope_sends_each_edited_profile_guide_to_interviewer(monkeypatch):
    from types import SimpleNamespace as NS
    from iam_sra.methodology_studio import default_config
    captured=[]
    provider=NS(name='openai',model='fixture-model',generate=lambda system,prompt,**kwargs:
                (captured.append(json.loads(prompt)) or Generation(json.dumps(wire()))))
    client=ConversationClient(provider=provider)
    cfg=default_config()
    edits={'citizen':'Citizen edit reaches hosted interviewer.',
           'organisational':'Organisation edit reaches hosted interviewer.',
           'technical':'Technology edit reaches hosted interviewer.'}
    for profile,text in edits.items():
        cfg['roadmaps'][profile]['stages'][1]['purpose']=text
    client.methodology_config=cfg
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED','1')
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED_PROFILES','citizen,organisational,technical')
    for profile in edits:
        client.natural_turn({'profile':profile,'depth':'adaptive','scope':{},
            'conversation':[{'role':'user','content':'A fictional test response.'}]})
    for profile,text in edits.items():
        guide=captured[list(edits).index(profile)]['guide']
        assert guide['roadmap_application']=='applied'
        assert guide['roadmap_id']==profile
        assert guide['roadmap'][1]['purpose']==text
        assert all(other==profile or all(row['purpose']!=edits[other] for row in guide['roadmap'])
                   for other in edits)


def test_invalid_or_unsupported_focus_never_changes_fn_coverage():
    chat=session()
    original=deepcopy(chat.fn.coverage)
    result=validate_turn(wire('Let us stay with that concern.',focus='invented-stage'),
                         {'profile':'citizen','depth':'short'})
    assert result['reply']=='Let us stay with that concern.'
    assert result['focus'] is None
    assert chat.fn.coverage==original


def test_spontaneous_first_policy_is_available_in_prompt_and_citizen_guide():
    from pathlib import Path
    from iam_sra.fn_interview import methodological_guide, GUIDANCE_VERSION
    prompt=(Path(__file__).parents[1]/'prompts/fn-interviewer-v2.txt').read_text()
    guide=methodological_guide('citizen','short')
    assert guide['guidance_version']==GUIDANCE_VERSION
    assert 'first ask openly' in guide['principles']
    assert 'Broad agreement with a supplied list is not independent identification' in guide['principles']
    assert 'first invite the participant\'s own views' in prompt
    assert 'do not treat each item as an independently raised concern' in prompt
    assert 'normally broaden reflection with relevant considerations' in prompt
    assert 'even without an explicit request for examples' in prompt
