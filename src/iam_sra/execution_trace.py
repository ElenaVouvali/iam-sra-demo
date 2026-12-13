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
        return {k: scrub(v) for k, v in value.items() if k.casefold() not in FORBIDDEN}
    if isinstance(value, (tuple, list)):
        return [scrub(v) for v in value]
    return value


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
            'unresolved':list(chat.fn.unresolved_gaps)}


class TurnTrace:
    def __init__(self, chat):
        self.chat = chat
        self.full = os.getenv('IAM_CHAT_DEV_TRACE_DETAIL') == 'full_synthetic'
        self.started = time.monotonic()
        self.record = {'turn_id':chat.revision+1, 'revision':chat.revision+1,
                       'utc':datetime.now(timezone.utc).isoformat(), 'events':[], 'notes':[],
                       'job_id':getattr(chat,'_execution_job_id',None),
                       'detail':'full_synthetic' if self.full else 'metadata', 'outcome':'unknown'}
        chat.execution_turns = getattr(chat, 'execution_turns', [])[-79:]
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
                    require_safe_data({'conversation':payload}, screening_receipts=self.chat._screening_receipts)
                    status = 'screened'
                except PrivacyError:
                    payload, status = {}, 'withheld_privacy'
        self.record['events'].append({'event_id':len(self.record['events'])+1,
            'parent_event_id':None, 'stage':stage, 'outcome':outcome, 'reason':reason,
            'component':component, 'offset_seconds':round(time.monotonic()-self.started,6),
            'utc':datetime.now(timezone.utc).isoformat(), 'data':payload,
            'content_status':status, 'counters':counts})

    def finish(self, before, message_offset, error):
        after = snapshot(self.chat)
        self.emit('state.commit', 'failed' if error else 'passed', data={
            'before':before, 'after':after, 'semantic_change':before != after})
        self.emit('reply', 'failed' if error else 'passed', reason=error or 'accepted',
                  data={'messages':self.chat.messages[message_offset:],
                        'stage':self.chat.stage}, component='chat_session.send')
        stages = {e['stage'] for e in self.record['events']}
        for stage in ('retrieval.result','verify','assessment.profile','assessment.indicator'):
            if stage not in stages:
                self.emit(stage, 'not_run', 'not_invoked')
        observed_failure=error or any(e['outcome']=='failed' for e in self.record['events'] if e['stage']=='provider.response')
        self.record['outcome'] = 'failed' if observed_failure else 'passed'
        self.record['wall_seconds'] = round(time.monotonic()-self.started,6)
        counters = {}
        for event in self.record['events']:
            for k, v in event['counters'].items():
                counters[k] = counters.get(k,0)+v
        self.record['counters'] = counters
        # Bound total diagnostic storage independently of conversation storage.
        while len(self.chat.execution_turns)>1 and len(json.dumps(self.chat.execution_turns,default=str))>2000000:
            self.chat.execution_turns.pop(0)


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
