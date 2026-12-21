"""One natural interview reply; research evidence is reviewed at handoff."""
from typing import Literal

from pydantic import Field

from .privacy import require_safe_data
from .schemas import Strict
from .execution_trace import emit

VERSION = 'fn-natural-turn-3.6.0'


class NaturalTurn(Strict):
    reply: str = Field(min_length=1, max_length=4000)
    action: Literal['continue', 'clarify', 'finish']
    focus: str | None = Field(default=None, max_length=80)


def _allowed_focus(request):
    from .fn_interview import methodological_guide
    profile = request.get('profile')
    if profile not in {'citizen', 'organisational', 'technical'}:
        return set()
    roadmaps = request.get('methodology_roadmaps')
    guide = methodological_guide(profile, request.get('depth', 'short'), roadmaps=roadmaps)
    return {stage['id'] for stage in guide['roadmap']}


def validate_turn(raw, request, sources=None):
    """Validate only the visible reply and broad operation.

    Focus is navigation context, not evidence or coverage. An unsupported
    optional focus is ignored while preserving the safe participant reply.
    """
    turn = NaturalTurn.model_validate_json(raw) if isinstance(raw, str) else NaturalTurn.model_validate(raw)
    require_safe_data(turn)
    result = turn.model_dump()
    if result['focus'] not in _allowed_focus(request):
        if result['focus'] is not None:
            emit('validate', 'passed', 'optional_focus_ignored',
                 data={'proposed_focus': result['focus'], 'accepted_focus': None},
                 component='natural_turn.validate_turn')
        result['focus'] = None
    return result


def _record_exposure(chat, row, reply, sources):
    linked = [sources[key] for key in sources] if sources else []
    # A model-generated response can be a question, acknowledgement or
    # information. The minimal reply contract deliberately does not classify
    # those intents. Keep the exact assistant turn in the chronological
    # transcript; create a formal exposure only when a permitted retrieved
    # source gives it explicit provenance.
    if not linked:
        return
    exposure_id = f'x{len(chat.exposures) + 1}'
    exposure = {
        'id': exposure_id,
        'kind': 'retrieved_source_information',
        'text': reply,
        'source': linked[0].get('source', linked[0]),
        'sources': linked,
        'source_ids': [source.get('id') for source in linked],
        'prior_knowledge': False,
        'newly_supplied_information': True,
        'actual_activity': False,
        'revision': chat.revision,
        'message_id': row['id'],
    }
    chat.exposures.append(exposure)
    row.setdefault('information_exposure_ids', []).append(exposure_id)
    row['model_generated'] = True
    row['source_ids'] = exposure['source_ids']


def run_turn(chat, text, client, indicator_client=None, score_client=None,
             retry_row=None, administrative=False):
    """Run one model-led turn and commit only transcript/provenance state."""
    import time
    from copy import deepcopy
    from .assessment import AssessmentError
    from .exception_diagnostics import report
    from .execution_trace import snapshot
    from .privacy import PrivacyError

    started = time.monotonic()
    row = retry_row or chat._user(text, act='answer', evidence_status=
                                  'interaction_only' if administrative else 'candidate_unreviewed')
    row['evidence_status'] = 'interaction_only' if administrative else 'candidate_unreviewed'
    row['interpretation_status'] = 'awaiting_assessment_review'
    emit('route', data={'path': 'minimal_natural_turn', 'administrative': administrative},
         component='natural_turn.run_turn')
    request = chat._request(text)
    before = snapshot(chat)
    emit('context.build', data={'request': request}, component='ChatSession._request')
    try:
        turn = client.natural_turn(request, chat.corpus)
    except (AssessmentError, ValueError, PrivacyError) as exc:
        report(exc, stage='conversation', operation='natural_turn.run_turn',
               provider=getattr(client, 'provider', None), recovery_attempted=False)
        if isinstance(exc, PrivacyError):
            raise
        chat.failed_turn_id = row['id']
        chat.failures.append({'stage': 'natural_turn', 'code': getattr(exc, 'code', 'generation'),
                              'revision': chat.revision})
        chat._assistant('I could not prepare a reply just now. Your message is saved; you can retry or pause.',
                        act='failure')
        emit('reply', 'failed', 'safe_recovery', data={'message': chat.messages[-1]},
             component='natural_turn.run_turn')
        return

    chat.failed_turn_id = None
    if not administrative and turn.get('focus') is not None:
        chat.conversation_focus = turn['focus']
    elif 'conversation_focus' not in vars(chat):
        chat.conversation_focus = None

    chat._assistant(turn['reply'], act='natural_reply')
    assistant = chat.messages[-1]
    assistant['model_generated'] = True
    assistant['interviewer_policy'] = VERSION
    # Receipt of authorised context, not a claim that any topic was offered.
    guide=getattr(client,'_natural_request',{}).get('guide') or {}
    assistant['methodology_context']={key:guide[key] for key in ('guidance_version','complete_topic_bank_sha256','topic_source') if guide.get(key) is not None}
    _record_exposure(chat, assistant, turn['reply'], getattr(client, 'knowledge_sources', {}))
    chat.calls += getattr(client, 'last_metrics', {}).get('generation_calls', 1)
    metrics = {'stage': 'natural_turn', 'generation_calls':
               getattr(client, 'last_metrics', {}).get('generation_calls', 1),
               'wall_seconds': round(time.monotonic() - started, 4),
               **deepcopy(getattr(client, 'last_metrics', {}))}
    chat.metrics.append(metrics)
    emit('conversation.contract', data={'reply': turn['reply'], 'action': turn['action'], 'focus': turn['focus']},
         component='natural_turn.validate_turn')
    emit('validate', data={'reply': 'passed', 'action': 'passed',
                           'focus': 'accepted_or_ignored', 'semantic_evidence_review': 'deferred_to_handoff'},
         component='natural_turn.validate_turn')
    emit('verify', 'not_run', 'ordinary_turn_semantic_verification_retired',
         component='natural_turn.run_turn')
    emit('state.commit', data={'before': before, 'after': snapshot(chat),
                               'candidate_evidence_committed': False},
         component='natural_turn.run_turn')
    emit('reply', data={'message': assistant}, component='natural_turn.run_turn')
    if turn['action'] == 'finish':
        chat.finish('model_led_conclusion', score_client)
