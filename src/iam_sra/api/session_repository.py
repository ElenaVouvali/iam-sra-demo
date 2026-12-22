"""Versioned current-state storage for FN sessions, with no executable serialization."""
from copy import deepcopy
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import time
from contextlib import contextmanager

from ..fn_interview import FNInterview
from ..settings import ROOT

SNAPSHOT = 5
DATABASE_SCHEMA = 2
SESSION_FIELDS = frozenset('''
    edit_epoch model_provenance inference_configuration depth depth_selection depth_history
    architecture_v2 synthetic assisted withdrawn profile context stage objective covered partial
    review_step _paused_stage _paused_prompt messages annotations priorities priority_history exposures
    preferences pending_comparison pending_explanation pending_correction visits revision calls
    metrics failures routing_events concerns adaptive_wordings adaptive_probes information_needs_handled
    failed_turn_id suggestion initial_results participant_review reviewer_feedback question_feedback
    indicator_results concern_projection stop_reason execution_turns developer_notes pending_question advancement_messages advancement_mode
    conversation_focus assessment_evidence_review _screening_receipts
    interview_termination_reason participant_review_completed started_at assessment_started_at assessment_completed_at
'''.split())
V4_SESSION_FIELDS = SESSION_FIELDS - {'started_at','assessment_started_at','assessment_completed_at'}
V3_SESSION_FIELDS = V4_SESSION_FIELDS - {'interview_termination_reason','participant_review_completed'}
V2_SESSION_FIELDS = V3_SESSION_FIELDS - {'_screening_receipts'}
LEGACY_SESSION_FIELDS = V2_SESSION_FIELDS - {'conversation_focus', 'assessment_evidence_review'}


def owner_key(owner):
    return sha256(owner.encode()).hexdigest()


def encode(chat, *, generation, receipts, pending, preview, retry):
    rubric = json.dumps(chat.source_scales, sort_keys=True, ensure_ascii=False)
    bank = json.dumps(chat.bank, sort_keys=True, ensure_ascii=False)
    state={}
    for key in SESSION_FIELDS:
        value=getattr(chat,key,[] if key in {'execution_turns','advancement_messages'} else {} if key=='developer_notes' else False if key=='advancement_mode' else None)
        state[key]=sorted(value) if key=='_screening_receipts' and isinstance(value,set) else deepcopy(value)
    return {
        'schema_version': SNAPSHOT,
        'state': state,
        'source_identity': {'rubrics': sha256(rubric.encode()).hexdigest(),
                            'bank': sha256(bank.encode()).hexdigest(), 'corpus': chat.corpus_sha256},
        'fn': {key: deepcopy(getattr(chat.fn, key)) for key in vars(FNInterview())},
        'generation': generation, 'receipts': receipts,
        'pending': pending, 'preview': preview, 'retry': retry,
    }


def restore(chat, body):
    body=deepcopy(body)
    snapshot=body.get('schema_version')
    old_v1=snapshot==1 and set(body.get('state',{}))==LEGACY_SESSION_FIELDS
    old_v2=snapshot==2 and set(body.get('state',{}))==V2_SESSION_FIELDS
    old_v3=snapshot==3 and set(body.get('state',{}))==V3_SESSION_FIELDS
    old_v4=snapshot==4 and set(body.get('state',{}))==V4_SESSION_FIELDS
    legacy_snapshot=old_v1
    if old_v1:
        body['state']['conversation_focus'] = None
        body['state']['assessment_evidence_review'] = None
    if old_v1 or old_v2:
        body['state']['_screening_receipts']=[]
    if old_v1 or old_v2 or old_v3 or old_v4:
        body['state']['interview_termination_reason']=None
        body['state']['participant_review_completed']=False
    if old_v1 or old_v2 or old_v3 or old_v4:
        body['state']['started_at']=None
        body['state']['assessment_started_at']=None
        body['state']['assessment_completed_at']=None
    body['schema_version']=SNAPSHOT
    for key in ('execution_turns','developer_notes','pending_question','advancement_messages','advancement_mode',
                'conversation_focus','assessment_evidence_review','interview_termination_reason','participant_review_completed',
                'started_at','assessment_started_at','assessment_completed_at'):
        body['state'].setdefault(key, [] if key in {'execution_turns','advancement_messages'} else
                                 {} if key=='developer_notes' else False if key=='advancement_mode' else None)
    if body['schema_version'] != SNAPSHOT or set(body['state']) != SESSION_FIELDS:
        raise ValueError('Unsupported persisted FN state.')
    identity = encode(chat, generation=0, receipts={}, pending=None, preview=None, retry=None)['source_identity']
    if identity != body['source_identity']:
        raise ValueError('Registered sources differ from the stored FN session.')
    if (chat.synthetic != body['state']['synthetic'] or chat.architecture_v2 != body['state']['architecture_v2']
            or chat.model_provenance != body['state']['model_provenance']):
        raise ValueError('Configured inference differs from the stored FN session.')
    if (set(vars(chat.fn)) != set(body['fn']) or body['fn']['version'] != chat.fn.version
            or body['fn']['strategy'] != chat.fn.strategy):
        raise ValueError('Persisted FN progression uses another specification or strategy.')
    saved_inference = body['state']['inference_configuration']
    # Studio preview intent is immutable session provenance. Rehydrate only
    # these bounded values before the exact inference-configuration check;
    # profile establishment remains the participant's conversational choice.
    if isinstance(saved_inference, dict):
        intended_profile=saved_inference.get('methodology_intended_profile')
        intended_depth=saved_inference.get('methodology_intended_depth')
        unified_studio = saved_inference.get('studio_unified_citizen') is True
        if unified_studio:
            if intended_profile is not None and intended_profile not in {'citizen','organisational','technical'}:
                raise ValueError('Persisted FN preview intent is invalid.')
            chat.inference_configuration['studio_unified_citizen'] = True
            chat.depth = 'adaptive'
            if intended_profile is not None:
                chat.inference_configuration['methodology_intended_profile'] = intended_profile
            provider_mode = saved_inference.get('provider_mode')
            model_provider = (getattr(chat, 'model_provenance', None) or {}).get('provider')
            if provider_mode is not None:
                if provider_mode not in {'mock','openai','anthropic','local'} or provider_mode != model_provider:
                    raise ValueError('Persisted FN preview provider identity is invalid.')
                chat.inference_configuration['provider_mode'] = provider_mode
        elif intended_profile is not None or intended_depth is not None:
            if (intended_profile not in {'citizen','organisational','technical'}
                    or intended_depth not in {'short','extended'}
                    or (intended_profile!='citizen' and intended_depth!='short')):
                raise ValueError('Persisted FN preview intent is invalid.')
            chat.inference_configuration['methodology_intended_profile']=intended_profile
            chat.inference_configuration['methodology_intended_depth']=intended_depth
    # This prompt-policy revision keeps an already-owned v2 session
    # recoverable. Its transcript and completed assessment remain untouched;
    # subsequent turns use the current prompt.
    if (body['state'].get('architecture_v2') and isinstance(saved_inference, dict)
            and (saved_inference.get('interviewer_prompt'),chat.inference_configuration.get('interviewer_prompt')) in {
                ('fn-natural-turn-3.0.0','fn-natural-turn-3.1.0'),
                ('fn-natural-turn-3.0.0','fn-natural-turn-3.2.0'),('fn-natural-turn-3.1.0','fn-natural-turn-3.2.0'),
                ('fn-natural-turn-3.0.0','fn-natural-turn-3.3.0'),('fn-natural-turn-3.1.0','fn-natural-turn-3.3.0'),
                ('fn-natural-turn-3.2.0','fn-natural-turn-3.3.0'),
                ('fn-natural-turn-3.0.0','fn-natural-turn-3.4.0'),('fn-natural-turn-3.1.0','fn-natural-turn-3.4.0'),
                ('fn-natural-turn-3.2.0','fn-natural-turn-3.4.0'),('fn-natural-turn-3.3.0','fn-natural-turn-3.4.0'),
                ('fn-natural-turn-3.0.0','fn-natural-turn-3.5.0'),('fn-natural-turn-3.1.0','fn-natural-turn-3.5.0'),
                ('fn-natural-turn-3.2.0','fn-natural-turn-3.5.0'),('fn-natural-turn-3.3.0','fn-natural-turn-3.5.0'),
                ('fn-natural-turn-3.4.0','fn-natural-turn-3.5.0'),
                ('fn-natural-turn-3.0.0','fn-natural-turn-3.6.0'),('fn-natural-turn-3.1.0','fn-natural-turn-3.6.0'),
                ('fn-natural-turn-3.2.0','fn-natural-turn-3.6.0'),('fn-natural-turn-3.3.0','fn-natural-turn-3.6.0'),
                ('fn-natural-turn-3.4.0','fn-natural-turn-3.6.0'),('fn-natural-turn-3.5.0','fn-natural-turn-3.6.0')}):
        old = deepcopy(saved_inference)
        current = deepcopy(chat.inference_configuration)
        old['interviewer_prompt'] = current['interviewer_prompt']
        if old == current and saved_inference['interviewer_prompt'] != current['interviewer_prompt']:
            body['state'].setdefault('routing_events',[]).append({'event':'interviewer_guidance_upgrade','from':saved_inference['interviewer_prompt'],'to':current['interviewer_prompt'],'historical_results_unchanged':True})
            body['state']['inference_configuration'] = deepcopy(chat.inference_configuration)
    if legacy_snapshot and isinstance(saved_inference, dict):
        old = deepcopy(saved_inference)
        current = deepcopy(chat.inference_configuration)
        old.pop('interviewer_prompt', None)
        current.pop('interviewer_prompt', None)
        if old == current:
            body['state']['inference_configuration'] = deepcopy(chat.inference_configuration)
    if chat.inference_configuration != body['state']['inference_configuration']:
        raise ValueError('Persisted FN session uses another inference configuration.')
    for key in SESSION_FIELDS:
        setattr(chat, key, body['state'][key])
    # Older snapshots did not carry receipts. Re-screen their committed
    # original messages once under the current policy before minting receipts;
    # subsequent assessment, validation and export can reuse the exact hashes.
    from ..privacy import screened_text_receipt, require_clean, VERSION as PRIVACY_VERSION
    stored=body['state'].get('_screening_receipts')
    prior_policies=sorted({x.rsplit(':',1)[0] for x in stored or [] if isinstance(x,str)})
    from ..privacy import CANDIDATE_VERSION
    if CANDIDATE_VERSION in prior_policies and PRIVACY_VERSION!=CANDIDATE_VERSION:
        raise ValueError('Private candidate privacy sessions require an explicit reverse-migration review.')
    texts={row.get('text') for row in chat.messages if row.get('role') in {'respondent','assistant'}
           and isinstance(row.get('text'),str)}
    expected={screened_text_receipt(text) for text in texts}
    valid=(isinstance(stored,list) and len(stored)<=4096 and
           all(isinstance(item,str) and item.startswith(PRIVACY_VERSION+':') for item in stored)
           and set(stored)==expected)
    if valid:
        chat._screening_receipts=set(stored)
    else:
        checked=set()
        for text in texts:
            if text not in checked:
                require_clean(text)
                checked.add(text)
        chat._screening_receipts=expected
        if prior_policies and prior_policies != [PRIVACY_VERSION]:
            chat.routing_events.append({'event':'privacy_policy_transition','from':prior_policies,'to':PRIVACY_VERSION,'texts_rescreened':True,'historical_results_unchanged':True})
    for key, value in body['fn'].items():
        setattr(chat.fn, key, value)
    return chat


class SessionRepository:
    def __init__(self, path):
        raw_path = Path(path).expanduser()
        if raw_path.is_symlink():
            raise ValueError('The session database must be a regular private file.')
        self.path = raw_path.resolve()
        if self.path.is_relative_to(ROOT / 'app') or self.path.is_relative_to(ROOT / 'references'):
            raise ValueError('Keep the session database outside application assets and sources.')
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(self.path, flags, 0o600)
        try:
            import stat
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('The session database must be owner-only (0600).')
        finally:
            os.close(fd)
        with self._db() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                db.executescript(Path(__file__).with_name('migrations').joinpath('001_fn_sessions.sql').read_text())
                version = 1
            if version == 1:
                db.executescript(Path(__file__).with_name('migrations').joinpath('002_minimal_interviewer.sql').read_text())
                version = 2
            if version != DATABASE_SCHEMA:
                raise ValueError('Unsupported session database migration version.')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                db.execute('PRAGMA secure_delete = ON')
                yield db
        finally:
            db.close()

    def save(self, sid, owner, created, version, body):
        now = time.time()
        with self._db() as db:
            cursor = db.execute('''INSERT INTO fn_session (id, owner_hash, created_at, updated_at, touched_at, session_version, body)
                VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET
                updated_at=excluded.updated_at, touched_at=excluded.touched_at,
                session_version=excluded.session_version, body=excluded.body
                WHERE fn_session.owner_hash=excluded.owner_hash AND fn_session.session_version = excluded.session_version - 1''',
                (sid, owner, created, now, now, version, json.dumps(body, ensure_ascii=False, allow_nan=False)))
            if cursor.rowcount != 1:
                raise ValueError('Persisted FN session version conflict.')

    def acquire(self):
        lock_path = self.path.with_suffix(self.path.suffix + '.lock')
        self._lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.release()
            raise ValueError('Another assessment service owns this session database.') from None

    def release(self):
        descriptor = getattr(self, '_lock_fd', None)
        if descriptor is not None:
            self._lock_fd = None
            os.close(descriptor)

    def touch(self, sid):
        with self._db() as db:
            db.execute('UPDATE fn_session SET touched_at=? WHERE id=?', (time.time(), sid))

    def delete(self, sid):
        with self._db() as db:
            db.execute('DELETE FROM fn_session WHERE id=?', (sid,))

    def load(self, ttl, max_age):
        now = time.time()
        with self._db() as db:
            db.execute('DELETE FROM fn_session WHERE created_at<=? OR touched_at<=?', (now-max_age, now-ttl))
            rows = db.execute('SELECT id, owner_hash, created_at, touched_at, session_version, body FROM fn_session').fetchall()
        return [(sid, owner, created, touched, version, json.loads(body))
                for sid, owner, created, touched, version, body in rows]
