"""Transcript-grounded evidence review performed only at assessment handoff."""
from typing import Literal

from pydantic import Field

from .assessment import AssessmentError
from .execution_trace import emit
from .schemas import Strict


class MessageReview(Strict):
    evidence_id: str
    disposition: Literal['testimony', 'mixed', 'interaction_only']
    modes: list[Literal['reported', 'hypothetical_or_normative', 'uncertain',
                        'declined', 'corrected_or_superseded']] = Field(max_length=5)


class ScopeReference(Strict):
    field: Literal['organisation_or_unit', 'responsibilities', 'technical_role',
                   'technical_object', 'object_version', 'intended_environment']
    evidence_id: str


class TranscriptReview(Strict):
    messages: list[MessageReview] = Field(max_length=120)
    scope: list[ScopeReference] = Field(max_length=8)


def review_transcript(client, chat):
    """Classify screened turns and resolve scope to original message IDs.

    The model returns references only. Python resolves every reference to the
    exact original respondent message; it never accepts generated quotations
    or generated paraphrases as testimony.
    """
    candidates = [row for row in chat.respondent_messages()
                  if row.get('evidence_status') == 'candidate_unreviewed'
                  or row.get('objective_id') not in {'perspective', 'area', 'citizen_duration'}]
    if not candidates:
        chat.assessment_evidence_review = {
            'status': 'completed', 'profile': chat.profile, 'messages': [], 'scope': [],
            'source': 'screened_original_transcript', 'revision': chat.revision,
        }
        return []
    if client is None or not hasattr(client, 'review_transcript'):
        raise AssessmentError('Transcript evidence review is unavailable; no transcript answer is accepted for scoring.',
                              code='evidence_review_unavailable')
    candidate_ids = {row['id'] for row in candidates}
    transcript = [{
        'id': row['id'],
        'role': 'respondent' if row['role'] == 'respondent' else 'interviewer',
        'text': row['text'],
        'source_ids': list(row.get('source_ids', [])),
        'evidence_status': row.get('evidence_status'),
    } for row in chat.messages if row.get('role') in {'respondent', 'assistant'}]
    payload = {'profile': chat.profile, 'depth': chat.depth, 'scope_context': chat.context,
               'respondent_ids': sorted(candidate_ids), 'transcript': transcript}
    emit('assessment.evidence_review', 'started', 'transcript_sent_for_assessment_review',
         data={'profile': chat.profile, 'respondent_ids': sorted(candidate_ids),
               'transcript': transcript}, component='assessment_evidence.review_transcript')
    import time
    started = time.monotonic()
    try:
        result = client.review_transcript(payload)
        result = TranscriptReview.model_validate(result).model_dump()
        decisions = {row['evidence_id']: row for row in result['messages']}
        if (set(decisions) != candidate_ids or len(decisions) != len(result['messages'])):
            raise AssessmentError('Evidence review must account for each original respondent turn exactly once.',
                                  code='evidence', field='messages')
        original_by_id = {row['id']: row for row in candidates}
        accepted = {}
        for evidence_id, decision in decisions.items():
            modes = decision['modes']
            if decision['disposition'] == 'interaction_only':
                if modes:
                    raise AssessmentError('Interaction-only turns cannot carry evidence modes.', code='evidence')
            elif not modes or 'corrected_or_superseded' in modes:
                raise AssessmentError('Active testimony requires a valid evidence mode.', code='evidence')
            accepted[evidence_id] = decision
        allowed_scope = {
            'citizen': set(),
            'organisational': {'organisation_or_unit', 'responsibilities'},
            'technical': {'technical_role', 'technical_object', 'object_version', 'intended_environment'},
        }.get(chat.profile, set())
        scope = {}
        for item in result['scope']:
            if item['field'] not in allowed_scope or item['field'] in scope:
                raise AssessmentError('Transcript scope references must be profile-specific and unique.', code='evidence')
            decision = accepted.get(item['evidence_id'])
            if not decision or decision['disposition'] == 'interaction_only':
                raise AssessmentError('Scope must resolve to respondent testimony.', code='evidence')
            scope[item['field']] = item['evidence_id']
        for row in candidates:
            decision = accepted[row['id']]
            row['assessment_evidence_modes'] = list(decision['modes'])
            row['interpretation_status'] = 'assessment_reviewed'
            row['evidence_status'] = ('interaction_only' if decision['disposition'] == 'interaction_only'
                                      else 'respondent_provided')
        for field, evidence_id in scope.items():
            chat.context[field] = original_by_id[evidence_id]['text']
            chat.context.setdefault('scope_evidence_ids', {})[field] = evidence_id
        if scope:
            chat.context['scope_status'] = 'respondent_described'
        chat.assessment_evidence_review = {
            'status': 'completed', 'profile': chat.profile,
            'messages': [{'evidence_id': key, **value} for key, value in accepted.items()],
            'scope': [{'field': field, 'evidence_id': key} for field, key in scope.items()],
            'source': 'screened_original_transcript', 'revision': chat.revision,
        }
        emit('assessment.evidence_review', 'passed', 'original_message_references_validated',
             data={'result': chat.assessment_evidence_review, 'scope': chat.context,
                   'accepted_evidence_ids': [row['id'] for row in chat.active_evidence()]},
             component='assessment_evidence.review_transcript')
        return chat.active_evidence()
    except Exception as exc:
        emit('assessment.evidence_review', 'failed', getattr(exc, 'code', 'review_failed'),
             data={'exception_class': type(exc).__name__, 'candidate_count': len(candidate_ids)},
             component='assessment_evidence.review_transcript')
        raise
    finally:
        metrics = getattr(client, 'last_metrics', {})
        calls = max(0, metrics.get('generation_calls', 0))
        chat.calls += calls
        chat.metrics.append({'stage':'assessment_evidence_review',
            'generation_calls':calls, 'wall_seconds':round(time.monotonic()-started, 4),
            **{key:metrics[key] for key in ('prompt_tokens','generated_tokens',
                                             'generation_http_seconds') if key in metrics}})
