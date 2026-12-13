"""Session-owned observable events. No telemetry service or model reasoning capture."""
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import time

SCHEMA = 'iam-sra-chat-decision-trace-2.0.0'
active = ContextVar('execution_trace', default=None)
FORBIDDEN = {'authorization', 'api_key', 'password', 'secret', 'encrypted_content',
             'reasoning_content', 'thinking', 'headers', 'access_token', 'dev_token'}


def scrub(value):
    if isinstance(value, dict):
        if value.get('type') in {'reasoning','thinking','redacted_thinking'}:
            return {'type':value['type'],'content_status':'opaque_transient_not_collected'}
        return {k: scrub(v) for k, v in value.items() if k.casefold() not in FORBIDDEN}
    if isinstance(value, (tuple, list)):
        return [scrub(v) for v in value]
    return value


def screen_artifact(payload,chat):
    from .privacy import require_safe_data
    fingerprint=digest(payload)
    receipts=getattr(chat,'_trace_screened_digests',set())
    if fingerprint in receipts:return
    screening=deepcopy(payload)
    screening.pop('system_sha256',None)
    if 'tools' in screening:
        from .knowledge_tool import TOOL
        if screening['tools']==[TOOL]:
            screening['tools']=[{'name':TOOL['name'],'description':TOOL['description'],'schema':TOOL['parameters']}]
    require_safe_data({'conversation':screening},screening_receipts=chat._screening_receipts)
    if len(receipts)>=1000:receipts.clear()
    receipts.add(fingerprint)
    chat._trace_screened_digests=receipts


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def enabled(chat):
    return (chat.synthetic and os.getenv('IAM_CHAT_ENV') == 'development'
            and os.getenv('IAM_CHAT_DEV_TRACE_ENABLED') == '1'
            and len(os.getenv('IAM_CHAT_DEV_TRACE_TOKEN', '')) >= 32)


def snapshot(chat):
    return {'stage':chat.stage, 'objective':chat.objective, 'profile':chat.profile,
            'scope':deepcopy(chat.context), 'coverage':deepcopy(chat.fn.coverage),
            'concerns':deepcopy(chat.concerns), 'priorities':deepcopy(chat.priorities),
            'active_evidence_ids':[m['id'] for m in chat.active_evidence()],
            'pending_question':deepcopy(getattr(chat, 'pending_question', None)),
            'unresolved':list(chat.fn.unresolved_gaps),'participant_review':deepcopy(chat.participant_review)}


from functools import lru_cache
@lru_cache(maxsize=1)
def runtime_provenance():
    import subprocess
    from .settings import ROOT
    try:
        commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
        dirty=bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True))
    except (OSError,subprocess.SubprocessError):commit=None;dirty=None
    return {'code_commit':commit,'dirty':dirty,'reasoning_capture':'disabled','schema_version':SCHEMA}


class TurnTrace:
    def __init__(self, chat):
        self.chat = chat
        self.full = os.getenv('IAM_CHAT_DEV_TRACE_DETAIL') == 'full_synthetic'
        self.started = time.monotonic()
        # A rolled-back retry shares a session revision but is a new execution.
        turn_id=max((t['turn_id'] for t in getattr(chat,'execution_turns',[])),default=0)+1
        self.record = {'turn_id':turn_id, 'revision':chat.revision+1,
                       'retry_of_turn_id':getattr(chat,'_execution_retry_of_turn_id',None),
                       'utc':datetime.now(timezone.utc).isoformat(), 'events':[], 'notes':[],
                       'job_id':getattr(chat,'_execution_job_id',None),
                       'detail':'full_synthetic' if self.full else 'metadata', 'outcome':'unknown','provenance':runtime_provenance()}
        maximum=min(200,max(10,int(os.getenv('IAM_CHAT_DEV_TRACE_MAX_TURNS','120'))))
        previous=getattr(chat,'execution_turns',[])
        chat.execution_turns=previous[-(maximum-1):]
        if len(previous)>=maximum:self.record['older_turns_evicted']=True
        chat.execution_turns.append(self.record)

    def emit(self, stage, outcome='passed', reason='observed', data=None, component='coordinator', **counts):
        if len(self.record['events']) >= 180:
            self.record['truncated'] = True
            return
        payload = {}
        status = 'not_collected'
        if self.full and data is not None:
            from .privacy import require_safe_data, PrivacyError
            payload = scrub(deepcopy(data))
            encoded = json.dumps(payload, ensure_ascii=False, default=str)
            if len(encoded.encode()) > 100000:
                payload, status = {'sha256':digest(payload)}, 'withheld_size'
            else:
                try:
                    screen_artifact(payload,self.chat)
                    status = 'screened'
                except PrivacyError:
                    payload, status = {}, 'withheld_privacy'
        self.record['events'].append({'event_id':len(self.record['events'])+1,
            'parent_event_id':next((e['event_id'] for e in reversed(self.record['events']) if e['stage']=='provider.request'),None) if stage.startswith('provider.') and stage!='provider.request' else None, 'stage':stage, 'outcome':outcome, 'reason':reason,
            'component':component, 'offset_seconds':round(time.monotonic()-self.started,6),
            'utc':datetime.now(timezone.utc).isoformat(), 'data':payload,
            'content_status':status, 'counters':counts})

    def finish(self, before, message_offset, error):
        after = snapshot(self.chat)
        self.emit('state.commit', 'failed' if error else 'passed', data={
            'before':before, 'after':after, 'semantic_change':before != after})
        if before.get('participant_review')!=after.get('participant_review'):
            self.emit('participant.review',data={'original_result':self.chat.suggestion,'review':self.chat.participant_review})
        visible_failure=any(m.get('act')=='failure' for m in self.chat.messages[message_offset:])
        observed_failure=bool(error or visible_failure)
        self.emit('reply', 'failed' if observed_failure else 'passed', reason=error or ('recovery_required' if visible_failure else 'accepted'),
                  data={'messages':self.chat.messages[message_offset:],
                        'stage':self.chat.stage}, component='chat_session.send')
        stages = {e['stage'] for e in self.record['events']}
        for stage in ('retrieval.result','verify','assessment.profile','assessment.indicator'):
            if stage not in stages:
                self.emit(stage, 'not_run', 'not_invoked')
        prior_failure=any(e['outcome']=='failed' for e in self.record['events'])
        attempted=bool(self.record['retry_of_turn_id'] or any(e['counters'].get('repair_calls',0)
            or e['counters'].get('retry_attempts',0) for e in self.record['events']))
        self.record['recovery']={'attempted':attempted,'succeeded':not observed_failure if attempted else None}
        if prior_failure or attempted:
            self.emit('recovery',('failed' if observed_failure else 'passed') if attempted else 'not_run',
                      'unrecovered' if observed_failure else 'accepted_after_failure',data=self.record['recovery'])
        self.record['outcome'] = 'failed' if observed_failure else 'passed'
        self.record['wall_seconds'] = round(time.monotonic()-self.started,6)
        counters = {}
        for event in self.record['events']:
            for k, v in event['counters'].items():
                counters[k] = counters.get(k,0)+v
        self.record['counters'] = counters
        # Bound total diagnostic storage independently of conversation storage.
        ceiling=min(16000000,max(250000,int(os.getenv('IAM_CHAT_DEV_TRACE_MAX_BYTES','8000000'))))
        while len(self.chat.execution_turns)>1 and len(json.dumps(self.chat.execution_turns,default=str))>ceiling:
            self.chat.execution_turns.pop(0)
            self.chat.execution_turns[0]['older_turns_evicted']=True


def emit(stage, outcome='passed', reason='observed', data=None, component='runtime', **counts):
    recorder = active.get()
    if recorder:
        recorder.emit(stage,outcome,reason,data,component,**counts)


def markdown(trace):
    lines = ['# Synthetic execution trace', '', 'Observable artifacts only; no hidden model reasoning.']
    for turn in trace['turns']:
        lines += ['', f"## Turn {turn['turn_id']} — {turn['outcome']}"]
        for e in turn['events']:
            lines += [f"### {e['stage']} ({e['outcome']})", '```json',json.dumps(e,ensure_ascii=False,indent=2),'```']
    return '\n'.join(lines)+'\n'


def replay(turn):
    """Offline structural validation only; never network or source-session mutation."""
    from .natural_turn import validate_turn, transition_error
    prompts = [e['data'] for e in turn['events'] if e['stage']=='context.build' and e['content_status']=='screened']
    proposals = [e['data'] for e in turn['events'] if e['stage']=='interpretation' and e['content_status']=='screened']
    if not prompts or not proposals:
        return {'status':'unavailable', 'reason':'full_screened_artifacts_required', 'network_calls':0}
    try:
        proposal=proposals[0]
        value=validate_turn(proposal['proposal'],prompts[0]['request'],proposal.get('sources',{}))
        return {'status':'passed', 'transition':transition_error(value,prompts[0]['request']),
                'network_calls':0,'limit':'Structural references only; no semantic or transport replay.'}
    except (ValueError,TypeError,KeyError) as exc:
        return {'status':'failed','reason':getattr(exc,'code','schema'),'network_calls':0}
    except Exception as exc:
        return {'status':'failed','reason':getattr(exc,'code','validation'),'network_calls':0}


from typing import Literal
from pydantic import Field
from .schemas import Strict

class Note(Strict):
    request_id: str = Field(pattern=r'^[a-f0-9-]{36}$')
    turn_id: int
    category: Literal['routing','context','prompt','retrieval_corpus','retrieval_ranking',
        'model_interpretation','grounding','validation','repair','state','scoring','transport','frontend','unknown']
    text: str = Field(max_length=1200)
    expected: str = Field(default='',max_length=1200)
