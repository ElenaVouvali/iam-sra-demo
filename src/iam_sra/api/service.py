"""Bounded, single-process session service with isolated candidate jobs.

The existing clients acquire the global non-reentrant LLM transport lock. This
module never acquires it. Candidate controllers are private copies: expired,
cancelled or timed-out work cannot commit a late result to a live session.
"""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import os
import re
import sqlite3
from pathlib import Path
from queue import Queue, Empty, Full
import secrets
import threading
import time
from uuid import uuid4
from .adapter import ControllerAdapter
from .session_kind import chat_session
from .errors import APIError
from .schemas import ActionRequest, JobView
from ..assessment import AssessmentError
from ..privacy import PrivacyError, require_safe_data

_log = logging.getLogger(__name__)


def _job_diagnostic(stage, category, code):
    """Keep only bounded enums and control-flow stages; never exception text."""
    safe_code = code if isinstance(code, str) and re.fullmatch(r'[a-z_]{1,40}', code) else 'other'
    return {'stage':stage,'category':category,'code':safe_code}


@dataclass
class Record:
    id: str
    owner: str
    engine: object
    created: float
    touched: float
    view: dict
    version: int = 0
    generation: int = 0
    busy: str | None = None
    preview: dict | None = None
    retry: dict | None = None
    receipts: OrderedDict = field(default_factory=OrderedDict)


@dataclass
class Job:
    id: str
    session_id: str
    owner: str
    generation: int
    action: str
    data: dict
    candidate: object
    deadline: float
    created: float
    version: int
    status: str = 'queued'
    finished: float | None = None
    error: dict | None = None
    # Safe process-local diagnostic for operator tests/traces. Never included
    # in JobView or any participant-facing API response.
    diagnostic: dict | None = None
    cancelled: threading.Event = field(default_factory=threading.Event)


class AssessmentService:
    def __init__(self, adapter=None, *, capacity=32, queue_size=8, session_ttl=3600,
                 session_max_age=14400, job_timeout=600, result_ttl=300,
                 result_capacity=128, clock=time.monotonic, repository=None, workers=1):
        self.adapter = adapter or ControllerAdapter()
        self.capacity = capacity
        self.session_ttl = session_ttl
        self.session_max_age = session_max_age
        self.job_timeout = job_timeout
        self.result_ttl = result_ttl
        self.result_capacity = result_capacity
        self.clock = clock
        self.records = {}
        self.jobs = OrderedDict()
        self.expired = OrderedDict()
        self.lock = threading.RLock()
        self.queue = Queue(maxsize=queue_size)
        self.stopped = threading.Event()
        self.repository = repository
        if not 1 <= workers <= 16:
            raise ValueError('Inference workers must be between 1 and 16.')
        self.storage_failed = False
        self.worker_count = workers
        if self.repository:
            self.repository.acquire()
            try:
                self._restore_sessions()
            except Exception:
                self.repository.release()
                raise
        self.workers = [threading.Thread(target=self._work, name=f'iam-sra-inference-{n}', daemon=True)
                        for n in range(workers)]
        self.worker = self.workers[0]
        self.sweeper = threading.Thread(target=self._sweep, name='iam-sra-expiry', daemon=True)
        for worker in self.workers:
            worker.start()
        self.sweeper.start()

    def _restore_sessions(self):
        from .session_repository import restore
        now, wall = self.clock(), time.time()
        for sid, owner, created, touched, version, body in self.repository.load(self.session_ttl, self.session_max_age):
            state = body['state']
            engine = self.adapter.create_chat(state['depth'], state['assisted'], sid)
            methodology = state.get('inference_configuration') or {}
            if methodology.get('methodology_version') is not None:
                from ..methodology_studio import LEGACY_BASE_IDENTITIES, pin
                pin(self.adapter, engine, methodology['methodology_version'], methodology.get('methodology_preview', False))
                historical_base = methodology.get('methodology_base_sha256')
                if historical_base in LEGACY_BASE_IDENTITIES:
                    engine.inference_configuration['methodology_base_sha256'] = historical_base
            engine = restore(engine, body)
            pending = body['pending']
            if pending:
                version += 1
            view = self.adapter.present(engine, sid, version)
            record = Record(sid, owner, engine, now-max(0, wall-created), now-max(0, wall-touched), view,
                            version=version, generation=body['generation']+bool(pending),
                            preview=None if pending else body['preview'], retry=pending or body['retry'],
                            receipts=OrderedDict(body['receipts']))
            from ..privacy import proportionate_candidate_policy
            if proportionate_candidate_policy():record.preview=None
            if record.preview:
                record.preview['binding'] = tuple(record.preview['binding'])
            self.records[sid] = record
            budget=self._financial_budget()
            if budget and getattr(engine,'stage',None)!='ended' and not getattr(engine,'withdrawn',False):
                try:budget.admit_interview(self._financial_identity(sid))
                except AssessmentError:
                    _log.warning('financial_resume_unreserved allocation=%s',budget.financial_allocation)
                    budget.restore_interview(self._financial_identity(sid))
            if pending:
                self._persist(record)

    def _financial_budget(self):
        provider=getattr(self.adapter,'provider',None)
        budget=getattr(provider,'budget',None)
        return budget if getattr(budget,'financial_mode',False) else None

    @staticmethod
    def _financial_identity(sid):
        return sha256(str(sid).encode()).hexdigest()

    def _release_financial_hold(self,sid):
        budget=self._financial_budget()
        if budget:budget.release_interview(self._financial_identity(sid))

    def _persist(self, record):
        if not self.repository:
            return
        from .session_repository import encode
        job = self.jobs.get(record.busy)
        pending = {'action': job.action, 'data': job.data} if job else None
        # Receipts retain only hashes and job IDs on disk, never old response views.
        receipts = [(key, (digest, (202, {'job_id': response[1]['job_id']})
                     if 'job_id' in response[1] else (200, {'restored_receipt': True})))
                    for key, (digest, response) in record.receipts.items()]
        if record.engine.withdrawn:
            self._storage_call(self.repository.delete, record.id)
        else:
            body = encode(record.engine, generation=record.generation, receipts=receipts,
                          pending=pending, preview=record.preview, retry=record.retry)
            self._storage_call(self.repository.save, record.id, record.owner,
                               time.time()-(self.clock()-record.created), record.version, body)

    def _storage_call(self, operation, *args):
        if self.storage_failed:
            raise APIError('storage_unavailable', 503)
        try:
            return operation(*args)
        except (sqlite3.Error, ValueError, OSError) as exc:
            self.storage_failed = True
            from ..exception_diagnostics import report, diagnostic
            report(exc,stage='persistence.failure',operation='AssessmentService._storage_call')
            failure=APIError('storage_unavailable', 503)
            failure.safe_diagnostic=diagnostic(exc,stage='persistence',operation='AssessmentService._storage_call')
            raise failure from None

    def _debug_job_failure(self, candidate, exc, metadata, phase):
        from ..execution_trace import enabled
        from ..exception_diagnostics import diagnostic, append_failure
        chat=chat_session(candidate)
        if chat is None or not enabled(chat):return
        detail=deepcopy(getattr(exc,'safe_diagnostic',None)) or diagnostic(exc,stage=phase,operation='AssessmentService._work',
                          provider=getattr(self.adapter,'provider',None))
        provider=getattr(self.adapter,'provider',None)
        if provider is not None:detail.update(provider=provider.name,model=provider.model)
        detail['candidate_committed']=False
        metadata['exception']=detail
        append_failure(chat,detail)

    def _set_retention_notice(self, engine):
        chat = chat_session(engine)
        if self.repository and chat and chat.messages and chat.messages[0]['act'] == 'introduction':
            text = chat.messages[0]['text']
            chat.messages[0]['text'] = text.replace(
                'Progress is held temporarily in memory; download a copy if you want to keep it. '
                'Contact follow-up and cross-day resume are unavailable.',
                'This browser can resume your saved interview until it expires. '
                'You can download a copy or delete your conversation. Contact follow-up is unavailable.')

    def _owner_key(self, owner):
        from .session_repository import owner_key
        return owner_key(owner) if self.repository else owner

    def close(self):
        self.stopped.set()
        with self.lock:
            for record in list(self.records.values()):
                self._invalidate(record)
            self.records.clear()
            for job in self.jobs.values():
                job.data = {}
                job.candidate = None
            if self.repository:
                self.repository.release()
        # The transport's external deadline bounds requests. A stuck external
        # call cannot be killed safely in a thread; its lane stays occupied and
        # its result is fenced out until the process is shut down.

    def _sweep(self):
        while not self.stopped.wait(.5):
            with self.lock:
                try:
                    self._prune()
                except APIError:
                    self.storage_failed = True

    def _invalidate(self, record):
        record.generation += 1
        record.preview = None
        record.retry = None
        record.receipts.clear()
        if record.busy:
            job = self.jobs.get(record.busy)
            if job:
                job.status = 'cancelled'
                job.finished = self.clock()
                job.data = {}
                job.candidate = None
                job.cancelled.set()
            record.busy = None

    def _prune(self):
        if self.storage_failed:
            raise APIError('storage_unavailable', 503)
        now = self.clock()
        for sid, record in list(self.records.items()):
            if now - record.touched >= self.session_ttl or now - record.created >= self.session_max_age:
                self._invalidate(record)
                self.expired[sid] = (record.owner, now)
                if self.repository:
                    self._storage_call(self.repository.delete, sid)
                self._release_financial_hold(sid)
                del self.records[sid]
        while len(self.expired) > self.capacity * 2:
            self.expired.popitem(last=False)
        for sid, (_, at) in list(self.expired.items()):
            if now - at > self.result_ttl:
                del self.expired[sid]
        for job in list(self.jobs.values()):
            if job.status in {'queued', 'running'} and now >= job.deadline:
                job.status = 'failed'
                job.cancelled.set()
                job.error = APIError('timeout', 504).public()
                job.diagnostic = _job_diagnostic('job_deadline','timeout','timeout')
                job.finished = now
                record = self.records.get(job.session_id)
                if record and record.busy == job.id:
                    record.busy = None
                    record.generation += 1
                    record.version += 1
                    job.version = record.version
                    record.view['version'] = record.version
                    record.preview = None
                    if job.action == 'chat_message':
                        record.retry = {'action': job.action, 'data': job.data}
                    self._persist(record)
                job.data = {}
                job.candidate = None
            if job.finished is not None and now - job.finished >= self.result_ttl:
                self.jobs.pop(job.id, None)
        finished = [job for job in self.jobs.values() if job.finished is not None]
        for job in finished[:-self.result_capacity]:
            self.jobs.pop(job.id, None)

    def _record(self, sid, owner):
        self._prune()
        owner = self._owner_key(owner)
        record = self.records.get(sid)
        if not record or record.owner != owner:
            if sid in self.expired and self.expired[sid][0] == owner:
                raise APIError('session_expired', 410)
            raise APIError('not_found', 404)
        now = self.clock()
        if self.repository and now - record.touched >= min(10, self.session_ttl / 4):
            self._storage_call(self.repository.touch, sid)
            record.touched = now
        elif not self.repository:
            record.touched = now
        return record

    def create(self, owner, mode='legacy', depth='short', assisted=False, *,
               methodology_version=None, methodology_preview=False):
        # Readiness and privacy work take place outside the store lock. Chat uses
        # its own controller and never constructs a legacy composite session.
        if self.repository and mode != 'chat':
            raise APIError('invalid_action', 409)
        sid = str(uuid4())
        engine = (self.adapter.create_chat(depth, assisted, sid) if mode == 'chat'
                  else self.adapter.create())
        if mode == 'chat':
            from ..methodology_studio import BASELINE, pin
            store = getattr(self.adapter, 'methodology_store', None)
            if (store and os.getenv('IAM_SRA_STUDIO_ENABLED') == '1' and engine.synthetic):
                # All new Studio conversations share one adaptive citizen
                # policy. Keep the historical short/extended representation
                # only on sessions created before this flag was introduced.
                engine.inference_configuration['studio_unified_citizen'] = True
                engine.depth = 'adaptive'
            if methodology_version is None and store and os.getenv('IAM_SRA_STUDIO_ENABLED') == '1' and engine.synthetic:
                active = store.active()
                methodology_version = active if active != BASELINE else None
            pin(self.adapter, engine, methodology_version, methodology_preview)
        self._set_retention_notice(engine)
        view = self.adapter.present(engine, sid, 0)
        with self.lock:
            self._prune()
            if len(self.records) >= self.capacity:
                raise APIError('capacity', 503)
            now = self.clock()
            record = Record(sid, self._owner_key(owner), engine, now, now, view)
            budget=self._financial_budget()
            if budget:budget.admit_interview(self._financial_identity(sid))
            try:self._persist(record)
            except Exception:
                if budget:budget.release_interview(self._financial_identity(sid))
                raise
            self.records[sid] = record
            return self._view(record)

    def owned_sessions(self, owner, *, diagnostics=False):
        with self.lock:
            if not diagnostics:self._prune()
            return [{'id': record.id, 'version': record.version, 'state': record.view['state'], 'mode': 'chat' if chat_session(record.engine) is not None else 'legacy'}
                    for record in self.records.values() if record.owner == self._owner_key(owner)
                    and (diagnostics or not getattr(record.engine, 'inference_configuration', {}).get('methodology_preview'))
                    and self.clock()-record.touched<self.session_ttl and self.clock()-record.created<self.session_max_age]

    def record_api_attempt(self,sid,owner,reason,exception=None):
        """Owner-scoped pre-turn metadata only; bounded and lost on restart."""
        from ..execution_trace import enabled
        with self.lock:
            try:record=self._diagnostic_record(sid,owner)
            except APIError:return
            chat=chat_session(record.engine)
            if chat is None or chat.withdrawn or not enabled(chat):return
            attempts=getattr(record,'api_attempts',[])[-31:]
            attempt={'reason':reason,'outcome':'failed','utc':time.time()}
            if exception is not None and os.getenv('IAM_CHAT_DEV_TRACE_DETAIL')=='full_synthetic':
                from ..exception_diagnostics import diagnostic
                from ..execution_trace import screen_artifact
                detail=deepcopy(getattr(exception,'safe_diagnostic',None)) or diagnostic(exception,stage='api',operation='api.errorhandler')
                try:screen_artifact({'diagnostic':detail},chat)
                except PrivacyError:pass
                else:attempt['diagnostic']=detail
            attempts.append(attempt)
            record.api_attempts=attempts

    def _diagnostic_record(self,sid,owner):
        """Owner/TTL checked read only: diagnostics remain readable when storage is fenced."""
        record=self.records.get(sid)
        now=self.clock()
        if (record is None or record.owner!=self._owner_key(owner)
                or now-record.touched>=self.session_ttl or now-record.created>=self.session_max_age):
            raise APIError('not_found',404)
        return record

    def developer_trace(self, sid, owner=None):
        """Developer credential AND the participant owner cookie are required."""
        from ..execution_trace import SCHEMA
        import os
        with self.lock:
            record = self._diagnostic_record(sid, owner) if owner is not None else self.records.get(sid)
            chat = chat_session(record.engine) if record else None
            if chat is None or chat.withdrawn or not chat.synthetic:
                raise APIError('not_found',404)
            if record.busy:
                raise APIError('session_busy',409)
            turns=deepcopy(getattr(chat,'execution_turns',[]))
            if os.getenv('IAM_CHAT_DEV_TRACE_DETAIL') != 'full_synthetic':
                for turn in turns:
                    for event in turn['events']:
                        event['data']={}
                        event['content_status']='not_collected'
            from ..execution_trace import screen_artifact
            for turn in turns:
                for event in turn['events']:
                    if event['data']:
                        try:screen_artifact(event['data'],chat)
                        except PrivacyError:event.update(data={},content_status='withheld_privacy')
            return {'session_id':sid,'trace_schema':SCHEMA,'turns':turns,
                    'notes':deepcopy(getattr(chat,'developer_notes',{})),'api_attempts':deepcopy(getattr(record,'api_attempts',[])),
                    'legacy_available':bool(chat.decision_traces),
                    'legacy_metadata':{'accepted_questions':None, 'state_after':{'stage':chat.stage,'objective':chat.objective},'status':'not_instrumented' if not turns else 'events_authoritative'},
                    'concern_projection':{'status':(chat.concern_projection or {}).get('status','unknown')}}

    def developer_note(self,sid,owner,body):
        from ..execution_trace import Note
        note=Note.model_validate(body)
        require_safe_data({'text':note.text,'expected':note.expected})
        with self.lock:
            record=self._record(sid,owner)
            chat=chat_session(record.engine)
            if not chat.synthetic or chat.withdrawn:
                raise APIError('not_found',404)
            if record.busy:
                raise APIError('session_busy',409)
            if not any(t['turn_id']==note.turn_id for t in getattr(chat,'execution_turns',[])):
                raise APIError('not_found',404)
            notes=getattr(chat,'developer_notes',{})
            if note.request_id in notes:
                if notes[note.request_id]!=note.model_dump():raise APIError('duplicate_conflict',409)
                return
            if len(notes)>=100:raise APIError('capacity',429)
            notes[note.request_id]=note.model_dump()
            chat.developer_notes=notes
            record.version+=1
            self._persist(record)

    def _view(self, record):
        value = deepcopy(record.view)
        value.update(version=record.version, busy_job=record.busy,
                     preview=None if not record.preview else {
                         'id': record.preview['id'], 'action': record.preview['action'],
                         'fields': deepcopy(record.preview['data']),
                         'message': 'Private details were removed. Confirm this cleaned text only if it still says what you meant.'},
                     retry_draft=deepcopy(record.retry))
        if self.repository and 'chat' in value:
            value['chat']['retention'] = 'authorised_browser_until_expiry'
        if record.busy:
            value['allowed_actions'] = ['reset']
        elif record.preview:
            value['allowed_actions'] = list(dict.fromkeys(value['allowed_actions'] + ['confirm_cleaned', 'discard_preview']))
        return value

    def read(self, sid, owner):
        with self.lock:
            return self._view(self._record(sid, owner))

    @staticmethod
    def _binding(record):
        engine = record.engine
        chat = chat_session(engine)
        if chat is not None:
            return (record.generation, record.version, chat.stage,
                    (chat.current_question or {}).get('id'),
                    (chat.pending or {}).get('id'), len(chat.exposures))
        return (record.generation, record.version, engine.state,
                (engine.current_question or {}).get('id'),
                (engine.pending or {}).get('id'), len(engine.information_exposures))

    @staticmethod
    def _fingerprint(action, data):
        # Called only AFTER input screening. No raw secret or rejected original
        # is hashed, retained in receipts, or copied into a queue entry.
        return sha256(json.dumps([action, data], sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def _receipt(self, record, key, fingerprint, result):
        record.receipts[key] = (fingerprint, deepcopy(result))
        while len(record.receipts) > 128:
            record.receipts.popitem(last=False)
        self._persist(record)
        return result

    def submit(self, sid, owner, raw):
        try:
            request, data = ActionRequest.parse(raw)
        except (ValueError, TypeError):
            raise APIError('invalid_request') from None
        action = request.action
        key = str(request.request_id)
        submission_version = request.expected_version
        # Check ownership before screening someone else's request or spending NLP.
        with self.lock:
            record = self._record(sid, owner)
            if (record.preview and action not in {'confirm_cleaned', 'discard_preview'}
                    and key not in record.receipts and submission_version == record.version):
                # A new submission supersedes the prior cleaned draft even if
                # its screening then fails. Keep neither the unsafe replacement
                # nor a confirmation that now refers to the wrong intended text.
                record.preview = None
                record.version += 1
                submission_version = record.version
                self._persist(record)
            chat=chat_session(record.engine)
            city_answer=bool(chat and chat.objective=='area')
        cleaned, changed = self.adapter.prepare(action, data, city_answer=city_answer)
        fingerprint = self._fingerprint(action, cleaned)
        with self.lock:
            record = self._record(sid, owner)
            if key in record.receipts:
                previous, response = record.receipts[key]
                if previous != fingerprint:
                    raise APIError('duplicate_conflict', 409)
                previous_job = response[1].get('job_id')
                if response[1].get('restored_receipt') or (previous_job and previous_job not in self.jobs):
                    return 200, {'session': self._view(record), 'duplicate': True, 'result_expired': True}
                return deepcopy(response)
            if submission_version != record.version:
                raise APIError('stale_action', 409)
            if record.busy and action != 'reset':
                raise APIError('session_busy', 409)
            allowed = self.adapter.allowed(record.engine)
            if action in {'confirm_cleaned', 'discard_preview'}:
                if not record.preview:
                    raise APIError('stale_action', 409)
            elif action not in allowed:
                raise APIError('invalid_action', 409)
            if action == 'confirm_cleaned':
                preview = record.preview
                if (not secrets.compare_digest(preview['id'], data['preview_id'])
                        or preview['binding'] != self._binding(record)):
                    raise APIError('stale_action', 409)
                action, cleaned = preview['action'], deepcopy(preview['data'])
                # Re-screen the cleaned operation rather than treating a token
                # as a privacy bypass. Confirmation cannot replace its payload.
                cleaned, changed_again = self.adapter.prepare(action, cleaned, city_answer=bool(chat_session(record.engine) and chat_session(record.engine).objective=='area'))
                if changed_again:
                    raise APIError('privacy', 422)
            elif action == 'discard_preview':
                record.preview = None
                record.version += 1
                return self._receipt(record, key, fingerprint, (200, {'session': self._view(record)}))
            self.adapter.validate_action(record.engine, action, cleaned)
            if action in {'chat_message','chat_feedback','chat_question_feedback'} and isinstance(cleaned.get('text'),str) and cleaned.get('text'):
                from ..privacy import register_screened_text
                register_screened_text(record.engine,cleaned['text'])
            if changed:
                record.version += 1
                record.preview = {'id': secrets.token_hex(24), 'action': action,
                                  'data': cleaned, 'binding': self._binding(record)}
                return self._receipt(record, key, fingerprint, (200, {'session': self._view(record)}))
            if action == 'chat_question_feedback':
                # Feedback is a privacy-screened, session-owned metadata edit.
                # Commit it synchronously so it cannot occupy an inference
                # worker or race a queued model generation.
                chat=chat_session(record.engine)
                old_version,old_view=record.version,record.view
                old_feedback=deepcopy(chat.question_feedback)
                old_receipts=deepcopy(record.receipts)
                try:
                    chat.record_question_feedback(cleaned.get('question_id') or cleaned.get('question_number'),
                                                  cleaned.get('text',''))
                    record.version+=1
                    record.view=self.adapter.present(record.engine,record.id,record.version)
                    return self._receipt(record,key,fingerprint,(200,{'session':self._view(record)}))
                except ValueError:
                    chat.question_feedback=old_feedback
                    record.version,record.view,record.receipts=old_version,old_view,old_receipts
                    raise APIError('invalid_action',409) from None
                except Exception:
                    chat.question_feedback=old_feedback
                    record.version,record.view,record.receipts=old_version,old_view,old_receipts
                    raise
            # A plain-language retry in the participant's own session can
            # resume only an unavailable/pending assessment. It cannot retry
            # another participant's job or replay a completed score.
            if action=='chat_message':
                from ..chat_session import direct_intent
                chat=chat_session(record.engine)
                if chat and direct_intent(cleaned.get('text',''))=='retry' and chat.assessment_retry_available():
                    action='chat_assessment_retry'
                    cleaned={'request_text':cleaned.get('text','')}
                    if action not in self.adapter.allowed(record.engine):
                        raise APIError('invalid_action',409)
            if action=='chat_assessment_retry':
                chat=chat_session(record.engine)
                if not chat or not chat.assessment_retry_available():
                    raise APIError('invalid_action',409)
            if action == 'reset':
                # Factory/resource checks run without holding the shared store.
                pass
            else:
                return self._enqueue(record, action, cleaned, key, fingerprint)
        old_chat = chat_session(record.engine)
        engine = (self.adapter.create_chat(old_chat.depth, old_chat.assisted, sid)
                  if old_chat is not None else self.adapter.create())
        if old_chat is not None:
            from ..methodology_studio import pin
            methodology = old_chat.inference_configuration
            pin(self.adapter, engine, methodology.get('methodology_version'), methodology.get('methodology_preview', False))
        self._set_retention_notice(engine)
        new_view = self.adapter.present(engine, sid, 0)
        with self.lock:
            record = self._record(sid, owner)
            if record.version != submission_version:
                raise APIError('stale_action', 409)
            self._invalidate(record)
            record.version += 1
            record.engine, record.view = engine, new_view
            return self._receipt(record, key, fingerprint, (200, {'session': self._view(record)}))

    def _enqueue(self, record, action, cleaned, key, fingerprint):
        # Reserve before changing the revision. Only a worker calls inference.
        if self.queue.full():
            raise APIError('queue_full', 429)
        if action in {'back', 'edit_answer', 'edit_context', 'correct_interpretation', 'indicator_edit', 'indicator_back', 'indicator_correct', 'select_indicators', 'start_assessment', 'indicator_scope', 'indicator_add_information', 'indicator_link','indicator_case'}:
            self._invalidate(record)
        now = self.clock()
        job = Job(str(uuid4()), record.id, record.owner, record.generation,
                  action, deepcopy(cleaned), deepcopy(record.engine), now + self.job_timeout,
                  now, record.version + 1)
        chat=chat_session(job.candidate)
        if chat is not None:
            turns=getattr(chat,'execution_turns',[])
            chat._execution_retry_of_turn_id=(turns[-1]['turn_id'] if turns and
                record.retry=={'action':action,'data':cleaned} else None)
        try:
            self.queue.put_nowait(job.id)
        except Full:
            raise APIError('queue_full', 429) from None
        self.jobs[job.id] = job
        record.busy = job.id
        record.preview = None
        record.retry = None
        record.version += 1
        return self._receipt(record, key, fingerprint,
                             (202, {'job_id': job.id, 'session': self._view(record)}))

    def developer_retry_assessment(self,sid,expected_version,request_id):
        """Queue an assessment-only retry for an owned synthetic dev session."""
        key=str(request_id)
        action='chat_assessment_retry';data={}
        fingerprint=self._fingerprint(action,data)
        with self.lock:
            self._prune()
            record=self.records.get(sid)
            chat=chat_session(record.engine) if record else None
            if (chat is None or not chat.synthetic or not chat.architecture_v2
                    or chat.withdrawn or os.getenv('IAM_CHAT_ENV')!='development'
                    or os.getenv('IAM_CHAT_DEV_TRACE_ENABLED')!='1'):
                raise APIError('not_found',404)
            if key in record.receipts:
                previous,response=record.receipts[key]
                if previous!=fingerprint:raise APIError('duplicate_conflict',409)
                previous_job=response[1].get('job_id')
                if response[1].get('restored_receipt') or (previous_job and previous_job not in self.jobs):
                    return 200,{'session':self._view(record),'duplicate':True,'result_expired':True}
                return deepcopy(response)
            if expected_version!=record.version:raise APIError('stale_action',409)
            if record.busy:raise APIError('session_busy',409)
            if chat.stage not in {'summary','review','review_addition'}:raise APIError('invalid_action',409)
            retryable=(bool(chat.suggestion and chat.suggestion.get('status')=='unavailable')
                or (chat.assessment_evidence_review or {}).get('status')=='unavailable'
                or any(row.get('status')=='unavailable' for row in chat.indicator_results))
            if not retryable:raise APIError('invalid_action',409)
            return self._enqueue(record,action,data,key,fingerprint)

    def _developer_synthetic_chat(self,sid):
        if os.getenv('IAM_CHAT_ENV')!='development' or os.getenv('IAM_CHAT_DEV_TRACE_ENABLED')!='1':
            raise APIError('not_found',404)
        record=self.records.get(sid)
        chat=chat_session(record.engine) if record else None
        if chat is None or not chat.synthetic or not chat.architecture_v2 or chat.withdrawn:
            raise APIError('not_found',404)
        return record,chat

    def developer_assessment_permissions(self,sid):
        with self.lock:
            self._prune()
            _,chat=self._developer_synthetic_chat(sid)
            from ..assessment_permissions import stage_permissions
            return stage_permissions(chat,self.adapter.provider)

    def developer_assessment_result(self,sid):
        with self.lock:
            self._prune()
            record,chat=self._developer_synthetic_chat(sid)
            if record.busy:raise APIError('session_busy',409)
            suggestion=chat.suggestion or {}
            profile_result={key:deepcopy(suggestion[key]) for key in
                ('status','scoring_outcome','level','anchor_id','explanation',
                 'boundary','gaps','considered_evidence_ids','alternative_anchor_id') if key in suggestion}
            anchor=suggestion.get('anchor') if isinstance(suggestion.get('anchor'),dict) else {}
            if anchor.get('label'):profile_result['anchor_label']=anchor['label']
            return {'session_id':sid,'version':record.version,'stage':chat.stage,
                'profile':chat.profile,'assessment_evidence_review':deepcopy(chat.assessment_evidence_review),
                'profile_result':profile_result,
                'indicator_statuses':[{'indicator_id':row.get('indicator_id'),'status':row.get('status'),
                    'level':row.get('level'),'reason':row.get('reason')}
                    for row in chat.indicator_results],
                'metrics':[deepcopy(row) for row in chat.metrics if row.get('stage') in
                    {'assessment_evidence_review','generic_profile_match','fn_indicator_batch'}],
                'assessment_revision':chat.revision}

    def developer_job(self,jid):
        with self.lock:
            self._prune()
            job=self.jobs.get(jid)
            if not job:raise APIError('not_found',404)
            self._developer_synthetic_chat(job.session_id)
            return JobView(id=jid,session_id=job.session_id,status=job.status,
                           version=job.version,error=job.error).model_dump()

    def _work(self):
        while not self.stopped.is_set():
            try:
                jid = self.queue.get(timeout=.2)
            except Empty:
                continue
            try:
                with self.lock:
                    self._prune()
                    job = self.jobs.get(jid)
                    if not job or job.status != 'queued':
                        continue
                    record = self.records.get(job.session_id)
                    if not record or record.generation != job.generation:
                        continue
                    job.status = 'running'
                    candidate, data = job.candidate, deepcopy(job.data)
                failure = None
                returned = None
                phase = 'controller_action'
                try:
                    # Preserve the participant's operational retry request
                    # before starting potentially lengthy assessment inference.
                    if job.action=='chat_assessment_retry' and data.get('request_text'):
                        from .session_kind import chat_session
                        retry_chat=chat_session(candidate)
                        if retry_chat is None:
                            raise APIError('invalid_action',409)
                        retry_chat.record_assessment_retry_request(data['request_text'])
                        # The durable recovery point must not alias the
                        # mutable object that assessment inference will use.
                        checkpoint_engine=deepcopy(candidate)
                        checkpoint_view=self.adapter.present(checkpoint_engine,job.session_id,job.version+1)
                        with self.lock:
                            current=self.records.get(job.session_id)
                            if (not current or current.generation!=job.generation
                                    or current.busy!=job.id or job.status!='running'):
                                continue
                            current.version+=1
                            job.version=current.version
                            current.engine,current.view=checkpoint_engine,checkpoint_view
                            current.retry={'action':'chat_assessment_retry','data':{}}
                            job.data,data={},{}
                            self._persist(current)
                    from ..inference import cancellation
                    candidate._execution_job_id=job.id
                    token = cancellation.set(job.cancelled)
                    try:
                        returned = self.adapter.apply(candidate, job.action, data, job.deadline)
                        # A finish request is a durable handoff. Commit the final
                        # accepted transcript and an assessment-only retry action
                        # before invoking the potentially long review/scoring path.
                        from .session_kind import chat_session
                        handoff=chat_session(candidate)
                        if handoff is not None and handoff.stage=='assessment_pending':
                            checkpoint_engine=deepcopy(candidate)
                            checkpoint_view=self.adapter.present(checkpoint_engine,job.session_id,job.version+1)
                            with self.lock:
                                current=self.records.get(job.session_id)
                                if (not current or current.generation!=job.generation
                                        or current.busy!=job.id or job.status!='running'):
                                    continue
                                current.version+=1
                                job.version=current.version
                                current.engine,current.view=checkpoint_engine,checkpoint_view
                                job.action,job.data='chat_assessment_retry',{}
                                data={}
                                current.retry={'action':'chat_assessment_retry','data':{}}
                                self._persist(current)
                            # Keep the same cancellation token and deadline active
                            # through evidence review and profile scoring.
                            returned=self.adapter.apply(candidate,'chat_assessment_retry',{},job.deadline)
                    finally:
                        cancellation.reset(token)
                    phase = 'response_view_export'
                    view = self.adapter.present(candidate, job.session_id, job.version + 1)
                except APIError as exc:
                    failure = exc
                    diagnostic=_job_diagnostic(phase,'api_error',exc.code)
                    self._debug_job_failure(candidate,exc,diagnostic,phase)
                except PrivacyError as exc:
                    category = ('generated_output_privacy' if exc.boundary == 'model_output' else
                                'response_view_export_privacy' if phase == 'response_view_export' else 'controller_state_privacy')
                    _log.warning('assessment_privacy_failure stage=%s category=%s entity_types=%s field_paths=%s',
                                 phase, category, sorted(exc.entity_types),
                                 sorted({row.get('field_path', 'root') for row in exc.findings}))
                    failure = APIError(exc.code, 503 if exc.code == 'privacy_unavailable' else 422)
                    diagnostic=_job_diagnostic(phase,category,exc.code)
                    self._debug_job_failure(candidate,exc,diagnostic,phase)
                    # These are schema paths and detector labels only; never
                    # retain the matched text or its surrounding context.
                    paths=sorted({str(row.get('field_path','root')) for row in exc.findings})[:8]
                    diagnostic['privacy_entity_types']=sorted(set(map(str,exc.entity_types)))[:8]
                    diagnostic['privacy_field_paths']=[p for p in paths
                        if re.fullmatch(r'[A-Za-z0-9_.\[\]-]{1,160}',p)]
                except AssessmentError as exc:
                    failure = APIError(exc.code if exc.code in {'timeout','gpu_unavailable','service_busy','budget_exhausted'} else 'model_failure', 503)
                    diagnostic=_job_diagnostic(phase,'assessment_error',exc.code)
                    self._debug_job_failure(candidate,exc,diagnostic,phase)
                except Exception as exc:
                    # No exception repr, traceback, model text or server address
                    # enters a response, retained job, access log or result.
                    failure = APIError('model_failure', 503)
                    diagnostic=_job_diagnostic(phase,'unexpected_exception','model_failure')
                    self._debug_job_failure(candidate,exc,diagnostic,phase)
                safe_failed_attempt = None
                if failure and job.action == 'answer' and candidate.failed_attempt:
                    try:
                        require_safe_data(candidate.failed_attempt)
                        safe_failed_attempt = deepcopy(candidate.failed_attempt)
                    except PrivacyError:
                        pass
                with self.lock:
                    self._prune()
                    record = self.records.get(job.session_id)
                    if (not record or record.generation != job.generation
                            or record.busy != job.id or job.status != 'running'):
                        continue
                    record.busy = None
                    record.version += 1
                    record.preview = None
                    original_engine, original_view=record.engine, record.view
                    if failure:
                        job.status, job.error = 'failed', failure.public()
                        job.diagnostic = diagnostic
                        if getattr(candidate,'synthetic',False) and getattr(candidate,'execution_turns',None):
                            record.engine.execution_turns=deepcopy(candidate.execution_turns)
                        if job.action=='indicator_suggest' and record.engine.indicators:
                            record.engine.indicators.note_suggestion_failure(failure.code)
                            try:
                                record.view=self.adapter.present(record.engine,job.session_id,record.version)
                            except (PrivacyError,APIError):
                                pass  # Keep the previous screened view if screening is unavailable.
                        if safe_failed_attempt:
                            record.engine.failed_attempt = safe_failed_attempt
                        if job.action in {'answer', 'correct_interpretation', 'ask_information', 'indicator_answer', 'indicator_correct', 'indicator_add_information', 'chat_message','chat_assessment_retry'}:
                            record.retry = {'action': job.action, 'data': data}
                    else:
                        active_chat = chat_session(candidate)
                        if active_chat is not None and active_chat.withdrawn:
                            record.receipts.clear()
                        record.engine, record.view = candidate, view
                        record.view['returned_text'] = returned
                        record.retry = None
                        job.status = 'completed'
                    try:
                        self._persist(record)
                    except APIError as exc:
                        # A failed durable commit must not leave the candidate
                        # evidence committed even in the fenced in-memory copy.
                        record.engine,record.view=original_engine,original_view
                        diagnostic=_job_diagnostic('persistence','storage_error',exc.code)
                        self._debug_job_failure(candidate,exc,diagnostic,'persistence')
                        if getattr(candidate,'execution_turns',None):
                            record.engine.execution_turns=deepcopy(candidate.execution_turns)
                        job.status,job.error,job.diagnostic='failed',exc.public(),diagnostic
                        job.finished,job.version=self.clock(),record.version
                        job.data,job.candidate={},None
                        raise
                    active_chat=chat_session(record.engine)
                    if active_chat is not None and (active_chat.stage=='ended' or active_chat.withdrawn):
                        self._release_financial_hold(record.id)
                    job.version = record.version
                    job.finished = self.clock()
                    job.data, job.candidate = {}, None
            except APIError:
                # A failed durable write fences subsequent reads and jobs out.
                continue
            finally:
                self.queue.task_done()

    def job(self, jid, owner):
        with self.lock:
            self._prune()
            job = self.jobs.get(jid)
            if not job or job.owner != self._owner_key(owner):
                raise APIError('not_found', 404)
            record = self._record(job.session_id, owner)
            # A timeout remains observable as a failure; correction/reset results
            # are unavailable even when a previously issued job ID is replayed.
            timeout_current = ((job.error or {}).get('code') == 'timeout'
                               and record.generation == job.generation + 1
                               and record.version == job.version)
            if record.generation != job.generation and not timeout_current:
                raise APIError('job_obsolete', 410)
            return JobView(id=jid, session_id=job.session_id, status=job.status,
                           version=job.version, error=job.error).model_dump()

    def export(self, sid, owner):
        with self.lock:
            record = self._record(sid, owner)
            if record.busy:
                raise APIError('session_busy', 409)
            if getattr(record.engine, 'withdrawn', False):
                raise APIError('not_found', 404)
            if chat_session(record.engine) is None and record.engine.state != 'final':
                raise APIError('invalid_action', 409)
            candidate, generation, version = deepcopy(record.engine), record.generation, record.version
        try:
            value = self.adapter.export(candidate)
        except PrivacyError as exc:
            _log.warning('assessment_privacy_failure stage=response_export category=response_view_export_privacy entity_types=%s field_paths=%s',
                         sorted(exc.entity_types), sorted({row.get('field_path', 'root') for row in exc.findings}))
            raise
        with self.lock:
            record = self._record(sid, owner)
            if record.generation != generation or record.version != version or record.busy:
                raise APIError('stale_action', 409)
        return value

    def research_export(self, sid):
        from ..research_record import research_record
        with self.lock:
            self._prune()
            record = self.records.get(sid)
            chat = chat_session(record.engine) if record else None
            if chat is None or chat.withdrawn or not chat.architecture_v2:
                raise APIError('not_found', 404)
            if record.busy:
                raise APIError('session_busy', 409)
            candidate, version = deepcopy(chat), record.version
        value = research_record(candidate)
        with self.lock:
            self._prune()
            if self.records.get(sid) is not record or record.version != version or record.busy:
                raise APIError('stale_action', 409)
        return value

    def save_snapshot(self, sid, owner, expected_version, idempotency_key, database_path):
        with self.lock:
            record = self._record(sid, owner)
            if record.version != expected_version:
                raise APIError('stale_action', 409)
            if record.busy:
                raise APIError('session_busy', 409)
            generation = record.generation
        payload = self.export(sid, owner)  # same screened projection as browser JSON export
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        digest = sha256(encoded.encode()).hexdigest()
        assessment = payload.get('indicator_assessment', {})
        classification = 'synthetic' if self.adapter.fixture else 'real'
        status = 'completed' if assessment.get('report_finished') else 'partial'
        metadata = {
            'application_version': payload.get('api_version'),
            'source_version': assessment.get('bank', {}).get('bank_version'),
            'questionnaire_version': assessment.get('questionnaire', {}).get('questionnaire_version'),
            'policy_version': assessment.get('policy_version'),
        }
        with self.lock:
            record = self._record(sid, owner)
            if record.version != expected_version or record.generation != generation or record.busy:
                raise APIError('stale_action', 409)
            try:
                path = Path(database_path).expanduser().resolve()
                path.parent.mkdir(parents=True, exist_ok=True)
                with sqlite3.connect(path, timeout=5, isolation_level=None) as db:
                    db.execute('PRAGMA journal_mode=WAL')
                    db.execute('''CREATE TABLE IF NOT EXISTS assessment_snapshots (
                        snapshot_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        session_revision INTEGER NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                        application_version TEXT, source_version TEXT, questionnaire_version TEXT, policy_version TEXT,
                        classification TEXT NOT NULL, assessment_status TEXT NOT NULL,
                        review_status TEXT NOT NULL DEFAULT 'unreviewed', training_eligible INTEGER NOT NULL DEFAULT 0,
                        permission_notice_version TEXT NOT NULL, save_acknowledgement TEXT NOT NULL,
                        idempotency_key TEXT NOT NULL, UNIQUE(session_id, payload_sha256), UNIQUE(session_id, idempotency_key))''')
                    db.execute('BEGIN IMMEDIATE')
                    previous = db.execute('SELECT snapshot_id,payload_sha256 FROM assessment_snapshots WHERE session_id=? AND idempotency_key=?', (sid, idempotency_key)).fetchone()
                    if previous:
                        if previous[1] != digest: raise APIError('duplicate_conflict', 409)
                        db.execute('COMMIT')
                        return {'snapshot_id': previous[0], 'saved': True, 'duplicate': True}
                    existing = db.execute('SELECT snapshot_id FROM assessment_snapshots WHERE session_id=? AND payload_sha256=?', (sid, digest)).fetchone()
                    if existing:
                        db.execute('COMMIT')
                        return {'snapshot_id': existing[0], 'saved': True, 'duplicate': True}
                    snapshot_id = str(uuid4())
                    db.execute('''INSERT INTO assessment_snapshots(snapshot_id,session_id,session_revision,payload_json,payload_sha256,
                        application_version,source_version,questionnaire_version,policy_version,classification,assessment_status,
                        permission_notice_version,save_acknowledgement,idempotency_key)
                        VALUES(?,?,?, ?,?,?,?,?,?,?,?,?,?,?)''', (snapshot_id,sid,expected_version,encoded,digest,
                        metadata['application_version'],metadata['source_version'],metadata['questionnaire_version'],metadata['policy_version'],
                        classification,status,'save-notice-1.0','I understand this stores a copy and does not enable training.',idempotency_key))
                    db.execute('COMMIT')
                    return {'snapshot_id': snapshot_id, 'saved': True, 'duplicate': False}
            except APIError:
                raise
            except (OSError, sqlite3.Error):
                raise APIError('save_unavailable', 503) from None

    def delete(self, sid, owner, expected_version):
        with self.lock:
            record = self._record(sid, owner)
            if record.version != expected_version:
                raise APIError('stale_action', 409)
            self._invalidate(record)
            if self.repository:
                self._storage_call(self.repository.delete, sid)
            self._release_financial_hold(sid)
            self.expired[sid] = (self._owner_key(owner), self.clock())
            del self.records[sid]
