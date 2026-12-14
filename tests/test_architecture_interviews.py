"""Synthetic journeys for natural interviewing and assessment-time evidence review."""
import json

import pytest

from iam_sra.chat_client import ChatClient
from iam_sra.chat_score import ChatScoreClient
from iam_sra.chat_session import ChatSession
from iam_sra.indicator_client import IndicatorClient
from iam_sra.inference import MockProvider
from iam_sra.research_record import participant_view, research_record
from iam_sra.settings import ROOT
from indicator_fixtures import bank


@pytest.mark.parametrize('profile,selection,scope_answer,scope_fields', [
    ('citizen','A. Citizen','I am concerned about noise and would want clear public information.',{}),
    ('organisational','B. Organisation or institution','Our logistics unit is responsible for medical transport planning.',
     {'organisation_or_unit':'Our logistics unit is responsible for medical transport planning.',
      'responsibilities':'Our logistics unit is responsible for medical transport planning.'}),
    ('technical','C. Technology expert or researcher','I am testing an insulated sample container prototype in a laboratory.',
     {'technical_role':'I am testing an insulated sample container prototype in a laboratory.',
      'technical_object':'I am testing an insulated sample container prototype in a laboratory.',
      'intended_environment':'I am testing an insulated sample container prototype in a laboratory.'}),
])
def test_profile_onboarding_natural_turn_evidence_review_and_score(profile,selection,scope_answer,scope_fields):
    calls=[]
    def respond(system,prompt,schema):
        request=json.loads(prompt)
        calls.append(request)
        if 'respondent_ids' in request:
            transcript={row['id']:row for row in request['transcript']}
            rows=[]
            for evidence_id in request['respondent_ids']:
                text=transcript[evidence_id]['text']
                rows.append({'evidence_id':evidence_id,'disposition':'testimony',
                             'modes':['hypothetical_or_normative'] if 'would want' in text else ['reported']})
            scope=[{'field':field,'evidence_id':next(eid for eid in request['respondent_ids']
                    if transcript[eid]['text']==value)} for field,value in scope_fields.items()]
            return {'messages':rows,'scope':scope}
        if 'anchors' in request:
            anchor=request['anchors'][3]
            evidence_id=request['originals'][0][0] if isinstance(request['originals'][0],list) else request['originals'][0]['id']
            aliases={f'evidence-{n}': row[0] if isinstance(row,list) else row['id']
                     for n,row in enumerate(request['originals'],1)}
            alias=next(key for key,value in aliases.items() if value==evidence_id)
            return {'selected_anchor_id':anchor['id'],'boundary_direction':'higher','alternative_anchor_id':None,
                    'citations':[{'evidence_id':alias}],
                    'explanation':'The respondent described a relevant activity within the stated scope.',
                    'boundary':'The adjacent level requires evidence of a more established and sustained capability.',
                    'material_conflict':False,'evidence_incomplete':False,'consistency_check':'consistent',
                    'consistency_evidence_ids':[]}
        if 'indicators' in request:
            return {'decisions':[{'indicator_id':item['indicator_id'],'applicability':'undetermined',
                                  'evidence':[],'reason':'No indicator-specific level is established by this synthetic test.',
                                  'match':None} for item in request['indicators']]}
        assert set(schema['properties'])=={'reply','action','focus'}
        return {'reply':'That is helpful context. What else would you want me to understand?',
                'action':'continue','focus':None}

    provider=MockProvider(respond)
    chat_client=ChatClient(provider=provider)
    score_client=ChatScoreClient(provider=provider)
    indicator_client=IndicatorClient(provider=provider)
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.fn.strategy='model_led_fn'
    chat.model_provenance={'provider':'mock','model':'scripted'}
    chat.send(selection,chat_client,indicator_client,score_client)
    assert chat.profile==profile
    chat.send('Coimbra',chat_client,indicator_client,score_client)
    chat.send(scope_answer,chat_client,indicator_client,score_client)
    answer=next(row for row in chat.respondent_messages() if row['text']==scope_answer)
    assert answer['evidence_status']=='candidate_unreviewed'
    assert chat.active_evidence()==[]
    assert chat.messages[-1]['text'].startswith('That is helpful context')

    chat.finish('synthetic_test',score_client)
    assert chat.assessment_evidence_review['status']=='completed'
    assert chat.stage=='summary'
    assert chat.active_evidence()
    for field in scope_fields:
        assert chat.context[field]==scope_answer
    chat.send('no changes',chat_client,indicator_client,score_client)
    assert chat.stage=='review'
    assert chat.suggestion['status']=='suggested'
    assert chat.suggestion['level']==4
    assert len(chat.indicator_results)==15
    assert participant_view(chat)['suggestion']['level']==4
    assert research_record(chat)['assessment_evidence_review']['status']=='completed'
    assert sum('conversation' in request for request in calls)==1
    assert sum('respondent_ids' in request for request in calls)==1
    assert sum('anchors' in request for request in calls)==1


@pytest.mark.presidio_live
def test_architecture_interviewer_prompt_passes_real_privacy_screen():
    from iam_sra.privacy import PrivacyError, require_clean
    prompt=(ROOT/'prompts/fn-interviewer-v2.txt').read_text(encoding='utf-8')
    try:
        assert require_clean(prompt)==prompt
    except PrivacyError as exc:
        if exc.code=='privacy_unavailable':
            pytest.skip('Pinned local privacy resources are unavailable.')
        raise
