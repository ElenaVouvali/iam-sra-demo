"""Bounded exception facts, never messages, source text, locals or request bodies."""
from pathlib import Path
import json
import re
import sqlite3
import traceback

import httpx
from pydantic import ValidationError
from .assessment import AssessmentError
from .privacy import PrivacyError
from .settings import ROOT

SAFE_CODES = frozenset('''schema evidence eligibility privacy privacy_unavailable semantic_support
 timeout transport service_busy budget configuration unavailable source_permission source_unavailable
 model_failure storage_unavailable invalid_request invalid_action stale_action duplicate_conflict
 session_busy session_expired not_found csrf origin queue_full capacity gpu_unavailable'''.split())


def category(exc):
    if isinstance(exc, PrivacyError):return 'privacy_rejection'
    if isinstance(exc, (ValidationError, json.JSONDecodeError)):return 'schema_validation'
    if isinstance(exc, sqlite3.Error):return 'persistence_failure'
    if isinstance(exc, httpx.TransportError):return 'provider_transport'
    if isinstance(exc, httpx.HTTPStatusError):return 'provider_http_failure'
    # SDK classes are recognised by their declared modules/types, not messages.
    ancestry={(t.__module__.split('.')[0],t.__name__) for t in type(exc).__mro__}
    if any((p,n) in ancestry for p in ('openai','anthropic')
           for n in ('APIConnectionError','APITimeoutError')):return 'provider_transport'
    if any((p,'APIStatusError') in ancestry for p in ('openai','anthropic')):return 'provider_http_failure'
    if isinstance(exc, AssessmentError):
        code=getattr(exc,'code',None)
        return {'schema':'schema_validation','evidence':'evidence_validation',
                'eligibility':'transition_validation','semantic_support':'semantic_rejection',
                'transport':'provider_transport','timeout':'timeout_or_cancellation',
                'budget':'budget_exhausted','service_busy':'provider_unavailable'}.get(code,'assessment_failure')
    if type(exc).__module__=='iam_sra.api.errors':return 'api_rejection'
    return 'unexpected_python_exception'


def diagnostic(exc, *, stage, operation, provider=None, recovery_attempted=False, recovery_succeeded=None):
    frames=[]
    for frame, lineno in traceback.walk_tb(exc.__traceback__):
        filename=Path(frame.f_code.co_filename)
        try:relative=filename.resolve().relative_to(ROOT)
        except (ValueError,OSError):continue
        # No private runtime filenames, source lines or external absolute paths.
        if relative.parts[0] not in {'src','scripts','tests','app'}:continue
        frames.append({'file':relative.as_posix(),'function':frame.f_code.co_name,'line':lineno})
    safe_code=getattr(exc,'code',None)
    name=type(exc).__name__
    result={'exception_class':name if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}',name) else 'Exception',
        'category':category(exc),'stage':stage,'operation':operation,
        'code':safe_code if isinstance(safe_code,str) and safe_code in SAFE_CODES else None,
        'frames':frames[-8:],'location':frames[-1] if frames else None,
        'recovery_attempted':recovery_attempted,'recovery_succeeded':recovery_succeeded}
    if isinstance(exc,PrivacyError):
        safe_findings=[]
        allowed_entities={'PERSON','LOCATION','EMAIL_ADDRESS','PHONE_NUMBER','CREDIT_CARD','IBAN_CODE',
                          'US_BANK_NUMBER','CRYPTO','AUTH_SECRET','PRIVATE_ADDRESS','IDENTIFIABLE_MEDICAL'}
        for finding in exc.findings[:8]:
            path=finding.get('field_path')
            entity=finding.get('entity_type')
            recognizer=finding.get('recognizer')
            confidence=finding.get('confidence')
            if (not isinstance(path,str) or len(path)>180
                    or not re.fullmatch(r'root(?:\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\])*',path)
                    or entity not in allowed_entities
                    or not isinstance(recognizer,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}',recognizer)
                    or isinstance(confidence,bool) or not isinstance(confidence,(int,float))
                    or not 0<=confidence<=1):
                continue
            safe_findings.append({'field_path':path,'entity_type':entity,'recognizer':recognizer,
                                  'confidence':round(float(confidence),3)})
        if safe_findings:result['privacy_findings']=safe_findings
    if provider is not None:
        result.update(provider=provider.name,model=provider.model)
    return result


def report(exc, *, stage, operation, provider=None, seconds=None, **recovery):
    """Only the existing gated context recorder can collect this payload."""
    from .execution_trace import active, emit
    if active.get() is None:
        if isinstance(exc, PrivacyError):
            import logging
            logging.getLogger(__name__).warning(
                "Assessment privacy diagnostic: %s",
                json.dumps(diagnostic(
                    exc, stage=stage, operation=operation,
                    provider=provider, **recovery
                ))
            )
        return
    data=diagnostic(exc,stage=stage,operation=operation,provider=provider,**recovery)
    payload={'diagnostic':data}
    if seconds is not None:payload['seconds']=seconds
    emit(stage,'failed',data['category'],data=payload,component=operation)


def append_failure(chat, data, *, stage='job.failure'):
    """Attach post-send job facts to its trace after the context recorder reset.

    This carries no candidate evidence into committed state. If there is no turn
    yet, retain nothing; API-attempt diagnostics cover pre-turn failures.
    """
    from .execution_trace import enabled, screen_artifact
    from datetime import datetime,timezone
    if not enabled(chat) or not getattr(chat,'execution_turns',None):return
    turn=chat.execution_turns[-1]
    payload={'diagnostic':data}
    status='not_collected'
    if turn['detail']=='full_synthetic':
        try:screen_artifact(payload,chat);status='screened'
        except PrivacyError:payload={};status='withheld_privacy'
    else:payload={}
    events=turn['events']
    if len(events)>=180:return
    events.append({'event_id':len(events)+1,'parent_event_id':None,'stage':stage,'outcome':'failed',
        'reason':data['category'],'component':data['operation'],
        'offset_seconds':max(turn.get('wall_seconds',0),events[-1]['offset_seconds'] if events else 0),
        'utc':datetime.now(timezone.utc).isoformat(),'data':payload,'content_status':status,'counters':{}})
    turn['outcome']='failed'
