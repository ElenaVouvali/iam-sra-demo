"""Translate pre-existing synthetic interpretations into the current wire schema."""
def natural_wire(old):
    interpretation = old['interpretation']
    return {
        'reply': old['message'],
        'action': 'conclude' if interpretation['action'] == 'conclude' else 'ask',
        'next_goal_id': interpretation['next_goal_id'],
        'coverage': interpretation['coverage'],
        'topics': interpretation.get('topics', []),
        'priorities': interpretation.get('priority_topics') or None,
        'context_facts': old.get('context_facts', []),
        'information_exposures': [],
    }
