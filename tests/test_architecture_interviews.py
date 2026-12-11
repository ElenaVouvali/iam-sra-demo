"""Full synthetic transport/controller journeys. No semantic judgments are calibrated here."""
import json

import pytest

from iam_sra.chat_client import ChatClient
from iam_sra.chat_score import ChatScoreClient
from iam_sra.chat_session import ChatSession
from iam_sra.fn_interview import FNInterview
from iam_sra.indicator_client import IndicatorClient
from iam_sra.inference import MockProvider
from iam_sra.research_record import participant_view, research_record
from iam_sra.settings import ROOT
from fn_fixture import reply
from indicator_fixtures import bank

FIXTURES = json.loads((ROOT/'eval/fn_golden_paths.json').read_text())['flows']


@pytest.mark.parametrize('flow', list(FIXTURES))
def test_four_interviews_through_real_clients_with_mock_generation(flow):
    profile = 'citizen' if flow.startswith('citizen') else flow
    depth = 'extended' if flow.endswith('extended') else 'short'
    answers = {row['id']: row for row in FIXTURES[flow]}
    calls = []
    def fixture(system, payload, schema):
        value = json.loads(payload)
        if 'anchors' in value:
            calls.append('profile')
            assert len(value['anchors']) == 9
            if profile == 'citizen':
                columns = value['original_columns']
                support = next(i for i, row in enumerate(value['originals'], 1)
                               if row[columns.index('objective')] == 'conditions')
                return {'selected_anchor_id': value['anchors'][4]['id'], 'boundary_direction': 'higher',
                        'citations': [{'evidence_id': f'evidence-{support}'}],
                        'explanation': 'You proposed changes to how the service should operate before it becomes regular.',
                        'boundary': 'Proposing changes is different from using evidence to compare the benefits, risks and trade-offs of service options.',
                        'material_conflict': False, 'evidence_incomplete': False, 'consistency_check': 'consistent',
                        'consistency_evidence_ids': []}
            return {'selected_anchor_id': None, 'boundary_direction': None, 'citations': [],
                    'explanation': 'This synthetic scoring fixture leaves the level undecided because the evidence boundary needs independent review.',
                    'boundary': None, 'material_conflict': False, 'evidence_incomplete': True,
                    'consistency_check': 'consistent', 'consistency_evidence_ids': []}
        if 'indicators' in value:
            calls.append('indicators')
            assert all(len(item['statements']) == 9 for item in value['indicators'])
            assert value['evidence']
            return {'decisions': [{'indicator_id': item['indicator_id'], 'applicability': 'undetermined',
                                   'evidence': [], 'match': None, 'reason': 'Unassessed in the synthetic fixture.'}
                                  for item in value['indicators']]}
        calls.append('interview')
        goal = value['fn']['evidence_goal']
        spec = answers.get(goal, {})
        kind = spec.get('answer_kind', 'uncertain')
        decision = reply(value, kind=kind, status='unknown' if kind == 'uncertain' else 'explored',
                         topics=spec.get('topics', []))
        candidates = [row['goal_id'] for row in value['fn'].get('eligible_next_objectives', [])]
        target = next((key for key in answers if key in candidates), candidates[0] if candidates else None)
        decision['interpretation'].update(current_goal_addressed=True, next_goal_id=target,
                                          action='advance' if target else 'conclude')
        decision['message'] = (FNInterview().current(profile, depth, target)['canonical_question']
                               if target else 'Thank you for sharing your views.')
        return decision

    provider = MockProvider(fixture)
    chat, scorer, indicator = ChatClient(provider=provider), ChatScoreClient(provider=provider), IndicatorClient(provider=provider)
    s = ChatSession(bank(), depth, synthetic=True)
    s.architecture_v2 = True
    s.fn.strategy = 'model_led_fn'
    s.model_provenance = {'provider': 'mock', 'model': 'scripted'}
    s.send({'citizen': 'A', 'organisational': 'B', 'technical': 'C'}[profile], chat, indicator, scorer)
    for _ in range(65):
        if s.stage != 'conversation':
            break
        assert 'profile' not in calls and 'indicators' not in calls
        answer = answers.get(s.objective, {}).get('answer', 'I am not sure.')
        s.send(answer, chat, indicator, scorer)
    assert s.stage == 'review', (flow, s.stop_reason, s.objective, s.messages[-2:])
    assert calls.count('profile') == 1
    assert calls.count('indicators') == 5
    assert s.suggestion['status'] == ('suggested' if profile == 'citizen' else 'abstained'), s.suggestion
    view = participant_view(s)
    assert len(view['scale']['anchors']) == 9 and 'indicator_assessments' not in view
    before = s.suggestion.copy()
    if profile == 'citizen':
        s.send('I disagree. The noise issue matters, but there is more to my situation.', chat)
        s.send('I also discussed delivery routes at a public meeting.', chat)
        if s.stage == 'review_addition':
            s.send('no changes', chat)
        assert s.participant_review['additional_evidence_ids']
        assert s.suggestion == before
    else:
        s.send('no changes', chat)
    assert s.stage == 'ended'
    record = research_record(s)
    assert record['classification'] == 'synthetic'
    assert len(record['indicator_assessments']) == 15
    assert not any(row['level'] for row in record['indicator_assessments'])
    assert record['aggregation_eligibility']['eligible'] is False


def test_general_response_and_unknown_local_facts_are_separate_exposures():
    s = ChatSession(bank(), synthetic=True)
    s.architecture_v2 = True
    s.profile = 'citizen'
    s.context['city'] = 'Coimbra'
    s.objective = 'healthcare_awareness'
    question = 'What is a geofence?'
    row = s._user(question, False)
    result = {'general_information': 'In general, a geofence is a virtual boundary linked to a geographic area.',
              'interpretation': {'information_request_quote': question}}
    assert s._respond_to_information_need(question, result, row)
    assert s.exposures[-1]['source']['status'] == 'model_general_information_unverified'
    assert s.exposures[-1]['prior_knowledge'] is False
    question = 'Is the service already operating in Coimbra?'
    row = s._user(question, False)
    result = {'general_information': 'In general, it operates already.', 'interpretation': {'information_request_quote': question}}
    assert s._respond_to_information_need(question, result, row)
    assert 'do not have verified information' in s.messages[-1]['text']
    assert s.exposures[-1]['categories'] == ['local_activity']
    assert s.active_evidence() == []


@pytest.mark.presidio_live
def test_architecture_interviewer_prompt_passes_real_privacy_screen():
    from iam_sra.privacy import PrivacyError, require_clean
    prompt = (ROOT / 'prompts/fn-interviewer-v2.txt').read_text(encoding='utf-8')
    try:
        assert require_clean(prompt) == prompt
    except PrivacyError as exc:
        if exc.code == 'privacy_unavailable':
            pytest.skip('Pinned local privacy resources are unavailable.')
        raise


@pytest.mark.parametrize('profile,objective,answer,scope,boundary', [
    ('organisational', 'planning_detail',
     'We identified the teams to involve and started drafting how deliveries would fit our operations.',
     {'organisation_or_unit':'Logistics planning unit', 'responsibilities':'Coordinate delivery schedules.'},
     'Putting resources and work arrangements in place would demonstrate preparation beyond the planning reported.'),
    ('technical', 'controlled_environment',
     'We validated the container in a laboratory with controlled temperature and vibration. We have no tests on representative routes.',
     {'technical_object':'Insulated container', 'object_version':'Prototype', 'intended_environment':'Clinic transport'},
     'Validation in a representative transport setting would need evidence beyond controlled laboratory testing.'),
])
def test_supported_non_citizen_profile_result_keeps_exact_scope(profile, objective, answer, scope, boundary):
    def score(_system, payload, _schema):
        request = json.loads(payload)
        assert len(request['anchors']) == 9
        assert all(request['scope'][key] == value for key, value in scope.items())
        return {'selected_anchor_id':request['anchors'][3]['id'], 'boundary_direction':'higher',
                'citations':[{'evidence_id':'evidence-1'}], 'explanation':'The activity you reported supports this provisional level.',
                'boundary':boundary, 'material_conflict':False, 'evidence_incomplete':False,
                'consistency_check':'consistent', 'consistency_evidence_ids':[]}
    s = ChatSession(bank(), synthetic=True)
    s.architecture_v2 = True
    s.profile = profile
    s.context.update(scope)
    s.objective = objective
    row = s._user(answer)
    s._report(score_client=ChatScoreClient(provider=MockProvider(score)))
    assert s.stage == 'review' and s.suggestion['status'] == 'suggested', s.suggestion
    assert s.suggestion['level'] == 4
    assert s.suggestion['citations'] == [{'evidence_id':row['id'], 'quote':answer}]
