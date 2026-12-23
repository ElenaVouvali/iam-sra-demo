"""Small labelled synthetic rehearsal script for an offline browser demonstration."""
import json


def demo_response(_system, payload, _schema):
    """Model-shaped mock replies; it never invents assessment evidence."""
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
    if 'respondent_ids' in user:
        rows={row.get('id'):row for row in user.get('transcript',[]) if row.get('role')=='respondent'}
        administrative={'profile_selection','stop','pause','assessment_declined','assessment_request',
                        'review_completion','participant_review_agreement','participant_review_disagreement'}
        return {'messages':[
            {'evidence_id': evidence_id,
             'disposition': 'interaction_only' if rows.get(evidence_id,{}).get('act') in administrative else 'testimony',
             'modes': [] if rows.get(evidence_id,{}).get('act') in administrative else ['uncertain'],
             'origins': [] if rows.get(evidence_id,{}).get('act') in administrative else ['uncertain_origin']}
            for evidence_id in user['respondent_ids']], 'topic_prompts': [], 'scope': []}
    if _schema and 'reply' in _schema.get('properties', {}):
        conversation=user.get('conversation',[])
        answer=next((row['content'] for row in reversed(conversation) if row['role']=='user'),'')
        previous_question=next((row['content'] for row in reversed(conversation[:-1])
                                if row['role']=='assistant'),'')
        if user.get('profile') is None and answer:
            # The offline provider simulates a semantic model response for an
            # explicit synthetic profile selection. Production clients use
            # the model's structured proposal, never this test-only helper.
            from .chat_session import explicit_profile
            selected=explicit_profile(answer)
            if selected:
                names={'citizen':'your own perspective','organisational':'an organisation','technical':'a technology'}
                return {'reply':f'Thanks. I will follow {names[selected]}. Which city or broad area, if any, would you like to discuss? You can keep it broad or decline.',
                    'action':'continue','focus':None,
                    'context_update':{'perspective':selected,'perspective_quote':answer,
                        'perspective_explicit':True,'city':None,'city_quote':None,'city_withheld':False}}
        if (user.get('profile')=='citizen'
                and answer.strip().casefold().rstrip('.!?') in {'no','no, i do not','no, i don\'t'}
                and not any('without a pilot sitting inside it' in row['content'].casefold()
                            for row in conversation if row['role']=='assistant')):
            text=('A drone is an aircraft that can fly without a pilot sitting inside it. '
                  'Drones can have different sizes and can be used for many different purposes.')
            return {'reply':text+' Would a short explanation of healthcare deliveries by drone be helpful?',
                    'action':'clarify','focus':None}
        if answer.strip().casefold() in {'what do you mean?','could you say that differently?','please clarify'}:
            return {'reply':f'I mean: {previous_question[:240]} You can answer in your own words.',
                    'action':'clarify','focus':None}
        if 'drone' in answer.lower() and ('explain' in answer.lower() or 'what is' in answer.lower()):
            text = ('A drone is an aircraft that can fly without a pilot sitting inside it. '
                    'Drones can have different sizes and can be used for many different purposes.')
            return {'reply':text,'action':'clarify','focus':None}
        if any(term in answer.casefold() for term in ('who handles','who would handle','does this operate','already operating','authorised in')):
            return {'reply':'I do not have verified information about a service or responsible body in your area. What would you want to know about it?',
                    'action':'continue','focus':None}
        tail=' '.join(answer.split())[:180]
        if user.get('profile')=='organisational':
            follow='What responsibilities does your organisation have in this area?'
        elif user.get('profile')=='technical':
            follow='What specific technology or component are you considering?'
        else:
            follow='What comes to mind for you about healthcare deliveries by drone?'
        return {'reply':f'Thank you for explaining that{": "+tail if tail else ""}. {follow}',
                'action':'continue','focus':None}
    return {'reply':'Tell me what you would like to explore.', 'action':'continue','focus':None}
