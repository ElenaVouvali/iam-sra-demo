"""Small natural-response contract and the FN coordinator's evidence boundary."""
from copy import deepcopy
import re
import time
from typing import Literal

from pydantic import Field
from .assessment import AssessmentError
from .chat_client import ContextFact, GoalEvidence, TopicEvidence
from .privacy import require_safe_data
from .schemas import Strict
from .execution_trace import emit

VERSION = 'fn-natural-turn-2.0.0'


class Evidence(GoalEvidence):
    evidence_kind: Literal['negative','hypothetical','normative','reported_knowledge','reported_action','reported_influence','uncertain','declined'] | None = None


class Exposure(Strict):
    text: str = Field(min_length=1, max_length=1200)
    category: str = Field(min_length=1, max_length=60)
    request_span: list[int] = Field(min_length=2, max_length=2)
    source_ids: list[str] = Field(max_length=3)
    claim_scope: Literal['general','project','local'] = 'general'


class NaturalTurn(Strict):
    reply: str = Field(min_length=1, max_length=2200)
    action: Literal['respond', 'clarify', 'rephrase', 'ask', 'conclude']
    message_intent: Literal['interaction_only','substantive','mixed'] | None = None
    next_goal_id: str | None
    scope_disposition: Literal['within_remit', 'outside_remit'] | None = None
    coverage: list[Evidence] = Field(max_length=6)
    topics: list[TopicEvidence] = Field(max_length=12)
    priorities: list[TopicEvidence] | None = Field(max_length=8)
    context_facts: list[ContextFact] = Field(max_length=4)
    information_exposures: list[Exposure] = Field(max_length=3)


def validate_turn(raw, request, sources):
    turn = NaturalTurn.model_validate_json(raw) if isinstance(raw, str) else NaturalTurn.model_validate(raw)
    require_safe_data(turn)
    reply_error = bool(re.search(r'\b(?:indicator-\d+|evidence-\d+|m[1-9]\d{0,5}|(?:CRL|ORL|TRL|SRL)\s*[1-9])\b', turn.reply))
    originals = {row['id']: row['text'] for row in request['original_context']}
    originals[request['current_answer_id']] = request['answer']
    allowed = request['fn']['allowed_objectives']
    applicable = {goal['goal_id'] for stage in request['fn'].get('stage_ledger', [])
                  for goal in stage['goals'] if goal['applicable']}
    for entry in turn.coverage:
        if (entry.goal not in allowed or (applicable and entry.goal not in applicable) or not entry.quote
                or entry.quote not in originals.get(entry.evidence_id, '')):
            raise AssessmentError('Coverage requires an allowed goal and exact active respondent evidence.', code='evidence')
    if turn.scope_disposition is not None:
        if request['profile'] != 'organisational' or not any(
                entry.goal in {'remit', 'outside_remit'} and entry.evidence_id == request['current_answer_id']
                for entry in turn.coverage):
            raise AssessmentError('Remit disposition requires exact organisational scope evidence.', code='evidence')
    for item in turn.topics + (turn.priorities or []):
        if item.quote not in request['answer']:
            raise AssessmentError('Topics and priorities require exact current respondent words.', code='evidence')
    for item in turn.context_facts:
        if item.quote not in request['answer']:
            raise AssessmentError('Scope facts require exact current respondent words.', code='evidence')
    for item in turn.information_exposures:
        start, end = item.request_span
        if (item.text not in turn.reply or not 0 <= start < end <= len(request['answer'])
                or not request['answer'][start:end].strip()
                or any(sid not in sources for sid in item.source_ids)):
            raise AssessmentError('Information exposures must resolve to the reply, request and retrieved sources.', code='evidence')
    accepted = turn.model_dump()
    if turn.message_intent=='interaction_only' or turn.action in {'clarify','rephrase'}:
        if any((turn.coverage,turn.topics,turn.context_facts,turn.priorities,turn.scope_disposition)):
            emit('validate','failed','interaction_annotations_rejected',data={'proposal':accepted})
        accepted.update(coverage=[],topics=[],context_facts=[],priorities=None,scope_disposition=None)
    if reply_error:
        # Valid evidence is independent of invalid participant-facing wording.
        # Retain neither rejected wording nor its explanation spans in retries.
        accepted['reply'] = 'Please continue with an appropriate interview reply.'
        accepted['information_exposures'] = []
        accepted['_reply_error'] = 'internal_information_in_reply'
    return accepted


def transition_error(turn, request):
    if turn.get('_reply_error'):
        return turn['_reply_error']
    fn = request['fn']
    target, action = turn['next_goal_id'], turn['action']
    if action in {'clarify','rephrase'}:
        return 'clarification_changed_target' if target not in {None,fn.get('evidence_goal')} else None
    if action == 'respond':
        return 'response_has_transition' if target is not None else None
    if action == 'conclude':
        if target is not None:
            return 'conclusion_has_target'
        return 'stages_unconsidered' if fn.get('unconsidered_stages') else None
    eligible = {row['goal_id'] for row in fn['eligible_next_objectives']}
    if target not in eligible and target != fn.get('eligible_current_follow_up'):
        return 'goal_not_eligible'
    return None


def commit_turn(chat, row, turn, sources):
    """Commit validated evidence before considering any fallible transition."""
    for entry in turn['coverage']:
        kind = entry['answer_kind']
        status = 'unknown' if kind == 'uncertain' else 'declined' if kind == 'declined' else entry['status']
        chat.fn.record(entry['goal'], entry['evidence_id'], status, kind)
        chat.covered.setdefault(entry['goal'], []).append(entry['evidence_id'])
        chat.annotations.append({'evidence_id':entry['evidence_id'],'indicator_ids':[],
            'answer_kind':kind,'goal_evidence':[deepcopy(entry)],'semantic_status':'structural_reference_validated'})
    chat._apply_context_facts({'context_facts': turn['context_facts']}, row['text'], row['id'])
    node = chat.fn.current(chat.profile, chat.depth, chat.objective) or {}
    field = node.get('context_field')
    if field and not chat.context.get(field) and chat.fn.coverage.get(chat.objective, {}).get('status') == 'explored':
        chat.context[field] = row['text']
        row.setdefault('context_fields', []).append(field)
        chat.context['scope_status'] = 'respondent_described'
    for item in turn['topics'] + (turn['priorities'] or []):
        label = (item.get('matches_topic') or item['topic']).strip()
        existing = next((topic for topic in chat.concerns if topic['topic'].casefold() == label.casefold()), None)
        if existing is None:
            existing = {'topic': label, 'kind': 'emerging_topic', 'evidence_ids': [],
                        'selected_priority': False, 'priority': False, 'explored': False,
                        'spontaneously_raised': True, 'suggested_by_interviewer': False,
                        'indicator_ids': [], 'mapping_status': 'not_mapped',
                        'interpretation_status': 'unreviewed', 'topic_type': item['topic_type']}
            chat.concerns.append(existing)
        existing['evidence_ids'] = list(dict.fromkeys(existing['evidence_ids'] + [row['id']]))
        existing['last_turn_id'] = row['id']
    if turn['priorities'] is not None:
        previous = [p['topic'] for p in chat.priorities]
        chat.priorities = [{'topic': (p.get('matches_topic') or p['topic']).strip(),
                            'evidence_id': row['id'], 'text': p['quote'], 'origin': 'respondent_selected'}
                           for p in turn['priorities']]
        selected = {p['topic'].casefold() for p in chat.priorities}
        for topic in chat.concerns:
            topic['selected_priority'] = topic['priority'] = topic['topic'].casefold() in selected
        chat.priority_history.append({'action': 'replace', 'evidence_id': row['id'],
                                      'previous_topics': previous, 'current_topics': list(selected),
                                      'revision': chat.revision})


def record_exposures(chat, row, turn, sources):
    for exposure in turn['information_exposures']:
        linked = [deepcopy(sources[sid]) for sid in exposure['source_ids']]
        eid = f'x{len(chat.exposures)+1}'
        chat.exposures.append({
            'id': eid, 'kind': 'retrieved_source_information' if linked else 'general_model_information',
            'categories': [exposure['category']], 'text': exposure['text'],
            'source': linked[0]['source'] if linked else {'status': 'model_general_information_unverified'},
            'sources': linked, 'source_id': exposure['source_ids'][0] if linked else None,
            'request_span': exposure['request_span'], 'request_evidence_id': row['id'],
            'request_objective': chat.objective, 'prior_knowledge': False,
            'newly_supplied_information': True, 'actual_activity': False, 'revision': chat.revision,
        })
        row.setdefault('information_exposure_ids', []).append(eid)


def run_turn(chat, text, client, indicator_client=None, score_client=None, retry_row=None, administrative=False):
    """One generation ordinarily, one source lookup and one bounded repair at most."""
    started = time.monotonic()
    row = retry_row or chat._user(text)
    if chat.calls >= chat.limits['calls']:
        chat._assistant('We have reached the processing limit. You can pause or finish this interview.', act='failure')
        return
    emit('route', data={'path':'natural','objective':chat.objective},component='natural_turn.run_turn')
    request = chat._request(text)
    request['fn']['unconsidered_stages'] = [
        stage['id'] for stage in chat.fn.model_led_unconsidered_stages(chat.profile, chat.depth, chat.concerns)]
    request['administrative_help']=administrative
    emit('context.build', data={'request':request},component='chat_session._request')
    try:
        turn = client.natural_turn(request, chat.corpus)
    except (AssessmentError, ValueError) as exc:
        from .exception_diagnostics import report
        report(exc,stage='validate',operation='natural_turn.run_turn',provider=getattr(client,'provider',None))
        from .privacy import PrivacyError
        if isinstance(exc, PrivacyError):
            raise
        chat.calls += getattr(client, 'last_metrics', {}).get('generation_calls', 0)
        chat.failed_turn_id = row['id']
        chat.failures.append({'stage': 'natural_turn', 'code': getattr(exc, 'code', 'schema'), 'revision': chat.revision})
        chat._assistant('I could not prepare a reply just now. Your message is saved. You can retry or pause.', act='failure')
        return
    emit('interpretation', data={'proposal':turn,'sources':client.knowledge_sources},component='natural_turn.validate_turn')
    emit('validate', data={'structural':'passed','semantic':'not_run'},component='natural_turn.validate_turn')
    chat.failed_turn_id = None
    from .semantic_verification import verify_turn
    if administrative:
        turn.update(coverage=[],topics=[],context_facts=[],priorities=None,scope_disposition=None,action='respond',next_goal_id=None,message_intent='interaction_only')
    turn=verify_turn(client,request,turn,chat)
    committed_substance=bool(turn['coverage'] or turn['topics'] or turn['context_facts'] or turn['priorities'])
    row['evidence_status']='respondent_provided' if committed_substance or turn.get('message_intent')=='substantive' else 'interaction_only'
    commit_turn(chat, row, turn, client.knowledge_sources)
    pending=getattr(chat,'pending_question',None)
    if pending and any(e['goal']==pending['objective_id'] for e in turn['coverage']):
        pending['answered']=True
    chat.calls += client.last_metrics.get('generation_calls', 0)
    # Keep one mutable metrics record, updated after any repair.
    metrics={'stage':'natural_turn','wall_seconds':time.monotonic()-started,**deepcopy(client.last_metrics)}
    chat.metrics.append(metrics)
    if turn.get('scope_disposition') == 'outside_remit':
        chat.context['scope_status'] = 'outside_remit'
        chat.partial = True
        chat.stop_reason = 'outside_organisation_remit'
        chat._assistant(turn['reply'] if not turn.get('_reply_error') else
                        'Those activities fall outside the responsibilities you described.', act='scope_clarification')
        chat._report(indicator_client, score_client)
        return
    # Recompute after committing evidence. A valid interpretation can make a
    # formerly eligible objective covered or make conclusion admissible.
    request['fn'] = chat.fn.snapshot(chat.profile, chat.depth, chat.objective, chat.context, chat.concerns,
                                      model_led_active=True)
    request['fn']['unconsidered_stages'] = [
        stage['id'] for stage in chat.fn.model_led_unconsidered_stages(chat.profile, chat.depth, chat.concerns)]
    error = transition_error(turn, request)
    if error:
        emit('repair', 'failed', error, data={'rejected':turn,'eligible_state':request['fn']},repair_calls=1)
        chat.routing_events.append({'event': 'natural_transition_rejected', 'reason': error,
                                    'target': turn['next_goal_id'], 'evidence_preserved': True})
        try:
            before = client.last_metrics.get('generation_calls', 0)
            turn = client.repair_natural_turn(request, turn, error)
            error = transition_error(turn, request)
            emit('repair', 'failed' if error else 'passed', error or 'corrected',data={'proposal':turn})
        except (AssessmentError, ValueError) as exc:
            from .exception_diagnostics import report
            report(exc,stage='repair',operation='natural_turn.run_turn',provider=getattr(client,'provider',None),
                   recovery_attempted=True,recovery_succeeded=False)
            error = 'repair_failed'
        finally:
            chat.calls += client.last_metrics.get('generation_calls', 0) - before
            metrics.update(deepcopy(client.last_metrics),wall_seconds=time.monotonic()-started)
        if error:
            chat.routing_events.append({'event': 'natural_transition_fallback', 'reason': error})
            eligible = chat.fn.model_led_next_objectives(chat.profile, chat.depth, chat.concerns, chat.objective)
            if eligible:
                chat._ask_fn(eligible[0], act='authored_fallback')
            elif not request['fn']['unconsidered_stages']:
                chat._report(indicator_client, score_client)
            else:
                chat._assistant('Which part would you like to clarify before we continue?', act='question')
            return
    # Evidence status is based on the original accepted interpretation, never
    # on the intentionally empty evidence fields of a presentation repair.
    if committed_substance:
        row['evidence_status']='respondent_provided'
    record_exposures(chat, row, turn, client.knowledge_sources)
    if turn['action'] == 'conclude':
        chat._assistant(turn['reply'], act='acknowledgement')
        chat._report(indicator_client, score_client)
    elif turn['action'] == 'ask':
        target = turn['next_goal_id']
        if target==chat.objective:
            chat.fn.followups[target]=chat.fn.followups.get(target,0)+1
        chat.objective = target
        if target not in chat.fn.asked:
            chat.fn.asked.append(target)
        chat._assistant(turn['reply'], target, 'question')
    elif turn['action'] in {'clarify','rephrase'}:
        pending=deepcopy(getattr(chat,'pending_question',None))
        chat._assistant(turn['reply'],act=turn['action'])
        if pending and turn['action']=='rephrase':
            pending.update(display_id=chat.messages[-1]['id'],text=turn['reply'],model_generated=True)
        chat.pending_question=pending
    else:
        chat._assistant(turn['reply'], act='supplied_information' if turn['information_exposures'] else 'acknowledgement')
    if turn['action'] != 'conclude':
        chat.messages[-1]['model_generated'] = True
        if turn['action']=='ask' and getattr(chat,'pending_question',None):
            chat.pending_question['model_generated']=True
    chat.routing_events.append({'event': 'natural_turn_accepted', 'action': turn['action'],
                                'target': turn['next_goal_id']})
