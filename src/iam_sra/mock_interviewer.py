"""Small labelled synthetic rehearsal script for an offline browser demonstration."""
import json

from .fn_interview import FNInterview


def demo_response(_system, payload, _schema):
    """Drive the real harness through valid wire shapes without semantic scoring."""
    user = json.loads(payload)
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
        if user.get('answer','').strip().casefold() in {'what do you mean?','could you say that differently?'}:
            return {'reply':'I mean the issues that matter to you; you can describe them in your own words.',
                'action':'clarify','message_intent':'interaction_only','next_goal_id':None,
                'coverage':[],'topics':[],'priorities':None,'context_facts':[],'information_exposures':[]}
        if 'drone' in user.get('answer', '').lower() and ('explain' in user['answer'].lower() or 'what is' in user['answer'].lower()):
            text = ('A drone is an aircraft that can fly without a pilot sitting inside it. '
                    'Drones can have different sizes and can be used for many different purposes.')
            return {'reply': text, 'action': 'respond', 'next_goal_id': None, 'coverage': [],
                    'topics': [], 'priorities': None, 'context_facts': [],
                    'information_exposures': [{'text':text, 'category':'drone_definition',
                                               'request_span':[0,len(user['answer'])], 'source_ids':[]}]}
        fn = user['fn']
        candidates = fn.get('eligible_next_objectives')
        if candidates is None:
            # Before the model-led handoff the registered snapshot intentionally
            # has no advance proposals. Simulate only its allowed onboarding
            # goals, rather than assuming the substantive-turn wire shape.
            closed = set(fn.get('covered_capabilities', {})) | {fn['evidence_goal']}
            candidates = [{'goal_id': goal} for goal in fn['allowed_objectives'] if goal not in closed]
        target = next((r['goal_id'] for r in candidates
                       if r['goal_id'] != fn['evidence_goal']), None)
        node = FNInterview().current(user['profile'], user['depth'], target)
        current = FNInterview().current(user['profile'], user['depth'], fn['evidence_goal'])
        field = (current or {}).get('context_field')
        facts = [{'field':field, 'quote':user['answer']}] if field else []
        return {'reply': node['canonical_question'] if node else 'Thank you for sharing your views.',
                'action': 'ask' if target else 'conclude', 'next_goal_id': target,
                'coverage': [{'goal': fn['evidence_goal'], 'evidence_id': user['current_answer_id'],
                              'quote': user['answer'], 'status': 'unknown', 'answer_kind': 'uncertain'}],
                'topics': [], 'priorities': None, 'context_facts': facts, 'information_exposures': []}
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
