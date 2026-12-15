"""Narrow, operator-created recovery packages from participant JSONL projections.

Participant exports are untrusted evidence, never internal session snapshots.
The operator supplies the last substantive respondent message after reviewing
the export; all later transcript rows remain preserved as historical context.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re
import secrets
import time

from .privacy import require_clean, screened_text_receipt


MESSAGE_ID = re.compile(r'm[1-9][0-9]{0,5}\Z')
PROFILES = {'citizen', 'organisational', 'technical'}
ACTS = {
    'introduction','perspective','question','authored_fallback','natural_reply','answer',
    'failure','retry_request','stop','pause','summary','summary_review','completion_notice',
    'result_review','assessment_gap','correction','review_addition','review_clarification',
    'self_assessment_scale','city_validation','supplied_information','methodology','recovery',
    'wrap_offer','explanation_permission','scope_clarification','preference','withdrawal',
    'profile_selection','profile_acknowledgement','city_acknowledgement',
}


def load_export(path, *, expected_session_id, resume_after_id):
    """Validate and privacy-screen a one-record participant JSONL projection."""
    raw = open(path, 'rb').read()
    if len(raw) > 2_000_000:
        raise ValueError('Recovery export exceeds the import limit.')
    rows = raw.splitlines()
    if len(rows) != 1:
        raise ValueError('Recovery accepts exactly one participant export record.')
    record = json.loads(rows[0])
    if not isinstance(record, dict) or record.get('export_profile') != 'participant_conversation':
        raise ValueError('Unsupported recovery export.')
    if record.get('classification') != 'synthetic' or record.get('session_id') != expected_session_id:
        raise ValueError('Export identity or synthetic classification does not match the authorised recovery.')
    conversation = record.get('conversation')
    if not isinstance(conversation, dict):
        raise ValueError('Conversation projection is missing.')
    profile, depth = conversation.get('profile'), conversation.get('depth')
    if profile not in PROFILES or depth not in {'short','extended'}:
        raise ValueError('Profile or depth is invalid.')
    source_messages = conversation.get('messages')
    if not isinstance(source_messages, list) or not 1 <= len(source_messages) <= 1000:
        raise ValueError('Transcript is missing or exceeds the recovery limit.')
    ids, roles, messages = set(), {}, []
    resume_index = None
    receipts = set()
    first_failure = next((i for i,row in enumerate(source_messages)
                          if isinstance(row,dict) and row.get('role')=='assistant' and row.get('act')=='failure'), None)
    for index, source in enumerate(source_messages):
        if not isinstance(source, dict):
            raise ValueError('Transcript message structure is invalid.')
        mid, role, text = source.get('id'), source.get('role'), source.get('text')
        if not isinstance(mid,str) or not MESSAGE_ID.fullmatch(mid) or mid in ids:
            raise ValueError('Transcript message identifiers are invalid.')
        if role not in {'assistant','respondent'} or not isinstance(text,str) or len(text)>12000:
            raise ValueError('Transcript message content is invalid.')
        act=source.get('act')
        if act not in ACTS:
            raise ValueError('Transcript message act is unsupported.')
        require_clean(text)
        receipts.add(screened_text_receipt(text))
        reply=source.get('in_reply_to')
        if reply is not None and (not isinstance(reply,str) or roles.get(reply)!='assistant'):
            raise ValueError('Transcript reply reference is invalid.')
        if type(source.get('active', True)) is not bool:
            raise ValueError('Transcript activity metadata is invalid.')
        if 'question_feedback_eligible' in source and type(source['question_feedback_eligible']) is not bool:
            raise ValueError('Transcript feedback eligibility metadata is invalid.')
        if 'question_feedback_number' in source and (type(source['question_feedback_number']) is not int or not 1<=source['question_feedback_number']<=1000):
            raise ValueError('Transcript feedback numbering metadata is invalid.')
        row={key:deepcopy(source[key]) for key in (
            'id','role','text','act','active','in_reply_to','question_feedback_eligible',
            'question_feedback_number') if key in source}
        row.setdefault('active', True)
        row['reconstructed']=True
        if first_failure is not None and index>=first_failure:
            # Keep the exported act as provenance while putting the archived
            # operational tail into the legacy launcher's already ignored
            # retry channel. This lets a safe code rollback restore the row
            # without feeding technical-failure exchanges back to the model.
            row['reconstructed_original_act']=act
            row['act']='retry_request'
        if role=='respondent':
            row['evidence_status']='candidate_unreviewed'
            row['interpretation_status']='awaiting_assessment_review'
            if first_failure is not None and index>first_failure:
                # This suffix is preserved verbatim as history but does not
                # become readiness evidence or active interviewer context.
                row['evidence_status']='interaction_only'
                row['interpretation_status']='operational_recovery_exchange'
        if role=='assistant' and first_failure is not None and index>=first_failure:
            row['historical_operational']=True
        ids.add(mid)
        roles[mid]=role
        messages.append(row)
        if mid==resume_after_id:
            if role!='respondent' or row.get('evidence_status')=='interaction_only':
                raise ValueError('Resume boundary must be a substantive respondent message.')
            resume_index=index
    if resume_index is None:
        raise ValueError('The reviewed resume boundary was not found.')
    resume_row=messages[resume_index]
    # Exact repeated text is retained but marked as dependent on the earlier
    # original. It is not treated as independent corroboration.
    for offset,later in enumerate(messages[resume_index+1:],start=resume_index+1):
        if later['role']=='respondent':
            earlier=next((row for row in messages[:offset]
                          if row['role']=='respondent' and row['text'].strip()==later['text'].strip()),None)
            if earlier:
                later['repeated_of_id']=earlier['id']
                later['evidence_status']='interaction_only'
                later['interpretation_status']='repeated_testimony_not_independent'
    feedback=conversation.get('question_feedback') or {}
    if not isinstance(feedback,dict) or len(feedback)>500:
        raise ValueError('Question feedback structure is invalid.')
    assistant_ids={row['id'] for row in messages if row['role']=='assistant'}
    safe_feedback={}
    for mid,value in feedback.items():
        if mid not in assistant_ids or not isinstance(value,dict):
            raise ValueError('Feedback reference does not resolve to an original assistant message.')
        text=value.get('text','')
        if not isinstance(text,str) or len(text)>4000:
            raise ValueError('Question feedback is invalid.')
        if text:
            require_clean(text)
            receipts.add(screened_text_receipt(text))
        number=value.get('question_number')
        if type(number) is not int or not 1<=number<=1000:
            raise ValueError('Question feedback number is invalid.')
        if any(type(value.get(flag,False)) is not bool for flag in ('provided','evidence','readiness_evidence','training_eligible')):
            raise ValueError('Question feedback flags are invalid.')
        safe_feedback[mid]={key:value.get(key) for key in ('question_number','text','provided','evidence',
            'readiness_evidence','training_eligible')}
    old_reviewer_feedback=conversation.get('reviewer_feedback')
    if isinstance(old_reviewer_feedback,dict) and isinstance(old_reviewer_feedback.get('text'),str):
        require_clean(old_reviewer_feedback['text'])
        receipts.add(screened_text_receipt(old_reviewer_feedback['text']))
    elif isinstance(old_reviewer_feedback,str):
        require_clean(old_reviewer_feedback)
        receipts.add(screened_text_receipt(old_reviewer_feedback))
    elif old_reviewer_feedback is not None and not isinstance(old_reviewer_feedback,(str,dict)):
        raise ValueError('Historical reviewer feedback structure is invalid.')
    return {
        'original_session_id':expected_session_id,
        'export_sha256':sha256(raw).hexdigest(),
        'profile':profile,'depth':depth,'assisted':bool(conversation.get('assisted',False)),
        'messages':messages,'question_feedback':safe_feedback,'screening_receipts':sorted(receipts),
        'resume_after_id':resume_row['id'],'resume_after_text':resume_row['text'],
        'old_suggestion':deepcopy(conversation.get('suggestion')),
        'old_initial_suggestion':deepcopy(conversation.get('initial_suggestion')),
        'old_summary':deepcopy(conversation.get('summary')),
        'old_completion':deepcopy(conversation.get('completion')),
        'old_stage':conversation.get('stage'),
        'old_participant_review':deepcopy(conversation.get('participant_review')),
        'old_reviewer_feedback':deepcopy(old_reviewer_feedback),
        'source_message_count':len(messages),'feedback_count':len(safe_feedback),
        'recovery_created_at':time.time(),
    }


def new_credential():
    token=secrets.token_urlsafe(32)
    return token,sha256(token.encode()).hexdigest()


def restore_projection(chat, payload, *, recovery_id, implementation_version):
    """Initialize new internal state around exact, re-screened exported dialogue."""
    chat.profile=payload['profile']
    chat.depth=payload['depth']
    chat.assisted=payload['assisted']
    chat.messages=deepcopy(payload['messages'])
    chat.question_feedback=deepcopy(payload['question_feedback'])
    chat._screening_receipts=set(payload['screening_receipts'])
    chat.stage='conversation'
    chat.partial=False
    chat.stop_reason=None
    chat.review_step=None
    chat.failed_turn_id=None
    chat.pending_comparison=None
    chat.pending_explanation=False
    chat.pending_correction=None
    chat.participant_review=None
    chat.suggestion=None
    chat.indicator_results=[]
    chat.assessment_evidence_review=None
    chat.revision=1
    chat.calls=0
    chat.execution_turns=[]
    chat.failures=[]
    chat.reviewer_feedback=deepcopy(payload.get('old_reviewer_feedback'))
    historical=payload.get('old_suggestion')
    if isinstance(historical,dict):
        chat.initial_results.append({'suggestion':deepcopy(historical),
            'reason':'participant_export_recovery_preserved_historical_assessment',
            'revision':0,'recovery_record_id':recovery_id})
    chat.reconstruction_provenance={
        'record_id':recovery_id,
        'original_session_id':payload['original_session_id'],
        'export_sha256':payload['export_sha256'],
        'recovered_at_utc':time.time(),
        'recovery_implementation':implementation_version,
        'source_message_count':payload['source_message_count'],
        'question_feedback_count':payload['feedback_count'],
        'original_stage':payload.get('old_stage','review'),
        'original_partial':True,
        'historical_summary_preserved':payload.get('old_summary'),
        'historical_completion_preserved':payload.get('old_completion'),
        'historical_participant_review_preserved':payload.get('old_participant_review'),
        'internal_receipts_request_ownership_and_progression_unavailable':True,
        'scope_reconstruction':'not_invented; any missing scope may be clarified naturally',
        'original_suggestion_preserved':deepcopy(historical),
        'assessment_after_resume_uses_complete_substantive_transcript':True,
    }
    chat.recovery_pending_resume=True
    chat.recovery_resume_after=payload['resume_after_id']
    # Keep every historical message. Operational failures and later exchanges
    # are excluded from live natural-turn context but remain in review/export.
    return chat
