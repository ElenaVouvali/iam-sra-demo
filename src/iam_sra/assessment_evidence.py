"""Transcript-grounded evidence review performed only at assessment handoff."""
from typing import Literal

from pydantic import Field
from pydantic import ValidationError

from .assessment import AssessmentError
from .execution_trace import emit
from .schemas import Strict

POLICY_VERSION = 'fn-transcript-review-origin-1.0.0'
ORIGIN_LABELS = frozenset({
    'spontaneous', 'prompted_endorsement', 'prompted_elaboration',
    'post_information_reasoning', 'reported_prior_knowledge', 'uncertain_origin',
})


class MessageReview(Strict):
    evidence_id: str
    disposition: Literal['testimony', 'mixed', 'interaction_only']
    modes: list[str] = Field(default_factory=list, max_length=5)
    origins: list[Literal['spontaneous', 'prompted_endorsement', 'prompted_elaboration',
                         'post_information_reasoning', 'reported_prior_knowledge',
                         'uncertain_origin']] = Field(default_factory=list, max_length=6)


class ScopeReference(Strict):
    field: Literal['organisation_or_unit', 'responsibilities', 'technical_role',
                   'technical_object', 'object_version', 'intended_environment']
    evidence_ids: list[str] = Field(min_length=1, max_length=6)


class TopicPrompt(Strict):
    message_id: str
    topic_indices: list[int] = Field(min_length=1,max_length=6)


class TranscriptReview(Strict):
    messages: list[MessageReview] = Field(max_length=120)
    topic_prompts: list[dict] = Field(default_factory=list,max_length=40)
    # Scope is useful metadata, but must not invalidate otherwise usable
    # testimony. Each scope row is validated independently below.
    scope: list[dict] = Field(default_factory=list, max_length=8)


def normalise_origin_fields(messages):
    """Treat malformed optional origin annotations as unknown, not as lost testimony."""
    if not isinstance(messages, list):
        return messages
    result=[]
    for row in messages:
        if not isinstance(row, dict):
            result.append(row)
            continue
        item=dict(row)
        origins=item.get('origins')
        item['origins']=list(dict.fromkeys(value for value in origins
            if isinstance(value,str) and value in ORIGIN_LABELS)) if isinstance(origins,list) else []
        result.append(item)
    return result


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
            'topic_exposures':[],
            'topic_observation_policy':'fn-topic-observation-1.0.0',
            'status': 'completed', 'policy_version':POLICY_VERSION,
            'profile': chat.profile, 'messages': [], 'scope': [],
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
        'act': row.get('act'),
        'active': row.get('active', True),
        'in_reply_to': row.get('in_reply_to'),
        'supersedes': row.get('supersedes'),
        'revision': row.get('revision'),
        'source_ids': list(row.get('source_ids', [])),
        'information_exposure_ids': list(row.get('information_exposure_ids', [])),
        'evidence_status': row.get('evidence_status'),
    } for row in chat.messages if row.get('role') in {'respondent', 'assistant'}]
    payload = {'profile': chat.profile, 'depth': chat.depth, 'scope_context': chat.context,
               'respondent_ids': sorted(candidate_ids), 'transcript': transcript}
    from .fn_interview import methodological_guide, topic_guidance_allowed
    allowed=topic_guidance_allowed(chat.profile,chat.depth,getattr(client,'provider',None))
    guide=methodological_guide(chat.profile,chat.depth,include_topics=allowed)
    payload['registered_topic_context']={key:guide[key] for key in ('registered_topics','topic_source','complete_topic_bank_sha256')}
    emit('assessment.evidence_review', 'started', 'transcript_sent_for_assessment_review',
         data={'profile': chat.profile, 'respondent_ids': sorted(candidate_ids),
               'transcript': transcript}, component='assessment_evidence.review_transcript')
    import time
    started = time.monotonic()
    try:
        from .privacy import trusted_assessment_context
        with trusted_assessment_context(chat):
            result = client.review_transcript(payload)
        if not isinstance(result,dict):
            raise AssessmentError('Transcript review must be an object.',code='schema')
        raw_scope=result.get('scope',[])
        if not isinstance(raw_scope,list):raw_scope=[]
        ignored_scope_rows=sum(not isinstance(item,dict) for item in raw_scope)
        try:
            result=TranscriptReview.model_validate({'messages':normalise_origin_fields(result.get('messages')),
                'scope':[item for item in raw_scope if isinstance(item,dict)], 'topic_prompts':[row for row in result.get('topic_prompts',[]) if isinstance(row,dict)][:40] if isinstance(result.get('topic_prompts',[]),list) else []}).model_dump()
        except ValidationError:
            raise AssessmentError('Transcript review did not match the evidence-reference contract.',
                                  code='schema',field='messages') from None
        decisions = {row['evidence_id']: row for row in result['messages']}
        if (set(decisions) != candidate_ids or len(decisions) != len(result['messages'])):
            raise AssessmentError('Evidence review must account for each original respondent turn exactly once.',
                                  code='evidence', field='messages')
        original_by_id = {row['id']: row for row in candidates}
        accepted = {}
        allowed_modes={'reported','hypothetical_or_normative','uncertain','declined','corrected_or_superseded'}
        for evidence_id, decision in decisions.items():
            # Mode annotations are optional cues, never a gate on accepted
            # testimony. The scorer sees the full dialogue and decides meaning.
            decision['modes']=([] if decision['disposition']=='interaction_only' else
                               [mode for mode in decision.get('modes',[]) if mode in allowed_modes])
            decision['origins']=([] if decision['disposition']=='interaction_only' else
                decision['origins'] or ['uncertain_origin'])
            accepted[evidence_id] = decision
        allowed_scope = {
            'citizen': set(),
            'organisational': {'organisation_or_unit', 'responsibilities'},
            'technical': {'technical_role', 'technical_object', 'object_version', 'intended_environment'},
        }.get(chat.profile, set())
        scope = {}
        scope_ids = {}

        for raw_item in result.get('scope', []):
            try:
                item = ScopeReference.model_validate(raw_item).model_dump()
            except Exception:
                ignored_scope_rows += 1
                continue
            field = item['field']
            ids = list(dict.fromkeys(item['evidence_ids']))
            if field not in allowed_scope or field in scope or any(
                    evidence_id not in accepted or accepted[evidence_id]['disposition']=='interaction_only'
                    for evidence_id in ids):
                ignored_scope_rows += 1
                continue
            # Preserve exact screened respondent words, in chronological order;
            # the reviewer supplies references, never generated scope prose.
            ordered_ids = [row['id'] for row in candidates if row['id'] in ids]
            scope[field] = '\n'.join(original_by_id[evidence_id]['text'] for evidence_id in ordered_ids)
            scope_ids[field] = ordered_ids
        for row in candidates:
            decision = accepted[row['id']]
            row['assessment_evidence_modes'] = list(decision['modes'])
            row['interpretation_status'] = 'assessment_reviewed'
            row['evidence_status'] = ('interaction_only' if decision['disposition'] == 'interaction_only'
                                      else 'respondent_provided')
        for field, evidence_id in scope.items():
            chat.context[field] = evidence_id
            chat.context.setdefault('scope_evidence_ids', {})[field] = scope_ids[field]
        if scope:
            chat.context['scope_status'] = 'respondent_described'
        observations=[]
        messages={row['id']:row for row in chat.messages}
        chronology={row['id']:i for i,row in enumerate(chat.messages)}
        for raw in result.get('topic_prompts',[]):
            try: observed=TopicPrompt.model_validate(raw)
            except ValidationError: continue
            message=messages.get(observed.message_id)
            topics=guide['registered_topics']
            if not message or message['role']!='assistant' or any(i<0 or i>=len(topics) for i in observed.topic_indices):continue
            observations.append({'message_id':message['id'],'chronology':chronology[message['id']],
                'topic_references':[{'index':i,'label':topics[i]} for i in observed.topic_indices],
                'source_identity':guide['topic_source'],'topic_bank_sha256':guide['complete_topic_bank_sha256'],
                'kind':'retrospective_topic_prompt_annotation','newly_supplied_information':False,
                'prior_knowledge':False,'readiness_evidence':False,
                'mapping_status':'model_reviewed_not_independently_verified'})
        chat.assessment_evidence_review = {
            'topic_exposures':sorted(observations,key=lambda row:row['chronology']),
            'topic_observation_policy':'fn-topic-observation-1.0.0',
            'status': 'completed', 'policy_version':POLICY_VERSION, 'profile': chat.profile,
            'messages': [{'evidence_id': key, **value} for key, value in accepted.items()],
            'scope': [{'field': field, 'evidence_ids': scope_ids[field]} for field in scope],
            'ignored_scope_annotations': ignored_scope_rows,
            'source': 'screened_original_transcript', 'revision': chat.revision,
        }
        emit('assessment.evidence_review', 'passed', 'original_message_references_validated',
             data={'result': chat.assessment_evidence_review, 'scope': chat.context,
                   'accepted_evidence_ids': [row['id'] for row in chat.active_evidence()]},
             component='assessment_evidence.review_transcript')
        return chat.active_evidence()
    except Exception as exc:
        from .exception_diagnostics import diagnostic
        emit('assessment.evidence_review', 'failed', getattr(exc, 'code', 'review_failed'),
             data={'diagnostic':diagnostic(exc,stage='assessment.evidence_review',
                  operation='assessment_evidence.review_transcript',provider=getattr(client,'provider',None)),
                  'candidate_count': len(candidate_ids)},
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
