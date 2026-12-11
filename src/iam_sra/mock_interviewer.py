"""Small labelled synthetic rehearsal script for an offline browser demonstration."""
import json

from .fn_interview import FNInterview


def demo_response(_system, payload, _schema):
    """Drive the real harness through valid wire shapes without semantic scoring."""
    user = json.loads(payload)
    if 'eligible_state' in user:
        user = {**user['conversation'], 'fn': user['eligible_state']}
    if 'indicators' in user:
        return {'decisions': [
            {'indicator_id': item['indicator_id'], 'applicability': 'undetermined', 'evidence': [],
             'match': None, 'reason': 'Offline synthetic rehearsal leaves this indicator unassessed.'}
            for item in user['indicators']]}
    if 'anchors' in user:
        return {'selected_anchor_id': None, 'boundary_direction': None, 'citations': [],
                'explanation': 'The offline rehearsal does not make a semantic readiness judgment.',
                'boundary': None, 'material_conflict': False, 'evidence_incomplete': True,
                'consistency_check': 'consistent', 'consistency_evidence_ids': []}
    if _schema and 'reply' in _schema.get('properties', {}):
        if 'drone' in user.get('answer', '').lower() and ('explain' in user['answer'].lower() or 'what is' in user['answer'].lower()):
            text = ('A drone is an aircraft that can fly without a pilot sitting inside it. '
                    'Drones can have different sizes and can be used for many different purposes.')
            return {'reply': text, 'action': 'respond', 'next_goal_id': None, 'coverage': [],
                    'topics': [], 'priorities': None, 'context_facts': [],
                    'information_exposures': [{'text':text, 'category':'drone_definition',
                                               'request_quote':user['answer'], 'source_ids':[]}]}
        fn = user['fn']
        target = next((r['goal_id'] for r in fn['eligible_next_objectives']
                       if r['goal_id'] != fn['evidence_goal']), None)
        node = FNInterview().current(user['profile'], user['depth'], target)
        return {'reply': node['canonical_question'] if node else 'Thank you for sharing your views.',
                'action': 'ask' if target else 'conclude', 'next_goal_id': target,
                'coverage': [{'goal': fn['evidence_goal'], 'evidence_id': user['current_answer_id'],
                              'quote': user['answer'], 'status': 'unknown', 'answer_kind': 'uncertain'}],
                'topics': [], 'priorities': None, 'context_facts': [], 'information_exposures': []}
    fn = user.get('fn', {})
    if not user.get('answer'):
        return {'message': user.get('last_question') or 'Which point would you like to clarify?'}
    answer = user['answer']
    goal = fn['evidence_goal']
    eligible = fn.get('eligible_next_objectives', [])
    target = eligible[0]['goal_id'] if eligible else None
    node = FNInterview().current(user['profile'], user['depth'], target)
    return {
        'message': node['canonical_question'] if node else 'Thank you for sharing your views.',
        'general_information': '',
        'interpretation': {
            'action': 'advance' if target else 'conclude', 'answer_kind': 'uncertain',
            'current_goal_addressed': True, 'answer_quote': answer,
            'coverage': [{'goal': goal, 'evidence_id': user['current_answer_id'],
                          'quote': answer, 'status': 'unknown', 'answer_kind': 'uncertain'}],
            'next_goal_id': target,
        },
    }
