"""One natural interview reply; research evidence is reviewed at handoff."""
from typing import Literal

from pydantic import Field

from .privacy import require_safe_data
from .schemas import Strict
from .execution_trace import emit

VERSION = 'fn-natural-turn-3.6.0'


class ContextUpdate(Strict):
    """Explicit, quote-grounded onboarding facts proposed in the same turn."""
    perspective: Literal['citizen', 'organisational', 'technical'] | None = None
    perspective_quote: str | None = Field(default=None, max_length=500)
    perspective_explicit: bool = False
    city: str | None = Field(default=None, max_length=100)
    city_quote: str | None = Field(default=None, max_length=500)
    city_withheld: bool = False


class NaturalTurn(Strict):
    reply: str = Field(min_length=1, max_length=4000)
    action: Literal['continue', 'clarify', 'finish']
    focus: str | None = Field(default=None, max_length=80)
    context_update: ContextUpdate | None = None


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
    update = result.get('context_update')
    if update:
        latest = next((row.get('content', '') for row in reversed(request.get('conversation', []))
                       if row.get('role') == 'user'), '')
        def grounded(quote):
            return bool(quote and quote in latest)
        if (not update.get('perspective_explicit') or not update.get('perspective')
                or not grounded(update.get('perspective_quote'))):
            update['perspective'] = None
            update['perspective_quote'] = None
            update['perspective_explicit'] = False
        if update.get('city') and not grounded(update.get('city_quote')):
            update['city'] = None
            update['city_quote'] = None
        if update.get('city_withheld') and not grounded(update.get('city_quote')):
            update['city_withheld'] = False
        if not (update.get('perspective') or update.get('city') or update.get('city_withheld')):
            result['context_update'] = None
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
             retry_row=None, administrative=False, preserve_answer=False):
    """Run one model-led turn and commit only transcript/provenance state."""
    import time
    from copy import deepcopy
    from .assessment import AssessmentError
    from .exception_diagnostics import report
    from .execution_trace import snapshot
    from .privacy import PrivacyError

    started = time.monotonic()
    row = retry_row or chat._user(text, act='answer', evidence_status=
                                  'interaction_only' if administrative and not preserve_answer else 'candidate_unreviewed')
    row['evidence_status'] = 'interaction_only' if administrative and not preserve_answer else 'candidate_unreviewed'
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
    update = turn.get('context_update') or {}
    if chat.profile is None and update.get('perspective') and update.get('perspective_explicit'):
        chat.profile = update['perspective']
        chat.context['perspective'] = update['perspective']
        row['context_fields'] = ['perspective']
        row['context_update_quote'] = update['perspective_quote']
        if chat.profile == 'citizen':
            if chat.inference_configuration.get('studio_unified_citizen'):
                chat.routing_events.append({'event':'unified_adaptive_citizen_methodology_selected',
                    'policy':'participant_led_context_sensitive','readiness_inferred':False})
            else:
                preview_depth=chat.inference_configuration.get('methodology_intended_depth')
                chat.depth_selection={'depth':chat.depth,'previous_depth':None,
                    'provenance':'studio_preview_variant' if preview_depth else 'application_default_no_prompt',
                    'evidence_id':None,'source':{'status':'studio_preview_variant'} if preview_depth else None,
                    'revision':chat.revision,'readiness_inferred':False,
                    'displayed_to_participant':False,'earlier_added_probes_not_reasked':[]}
                chat.depth_history.append(deepcopy(chat.depth_selection))
                chat.fn.record('citizen_duration',None,'not_applicable')
                chat.routing_events.append({'event':'citizen_depth_selected_without_question',
                    'depth':chat.depth,'readiness_inferred':False})
        nodes = chat.fn.nodes(chat.profile, chat.depth)
        first = next((node for node in nodes if node.get('id') not in {'perspective'}
                      and not (chat.inference_configuration.get('studio_unified_citizen')
                               and node.get('response_type') == 'citizen_depth')), None)
        if first:
            chat.objective = first['id']
    if update.get('city') and chat.profile == 'citizen':
        chat.context.update(city=update['city'], city_status='unverified', scope_status='partially_established')
        row.setdefault('context_fields', []).append('city')
        row['context_update_quote'] = update.get('city_quote')
    elif update.get('city_withheld') and chat.profile == 'citizen':
        chat.context.update(city=None, city_status='withheld', scope_status='partially_established')
        row.setdefault('context_fields', []).append('city')
        row['context_update_quote'] = update.get('city_quote')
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
    assistant['methodology_context']={key:guide[key] for key in ('guidance_version','complete_topic_bank_sha256','topic_source','roadmap_id','roadmap_stage_ids','roadmap_application','roadmap_reason') if guide.get(key) is not None}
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
                               'candidate_evidence_committed': False,
                               'validated_context_fields': row.get('context_fields', [])},
         component='natural_turn.run_turn')
    emit('reply', data={'message': assistant}, component='natural_turn.run_turn')
    if turn['action'] == 'finish':
        chat.finish('model_led_conclusion', score_client)
