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

SNAPSHOT = 3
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
'''.split())
V2_SESSION_FIELDS = SESSION_FIELDS - {'_screening_receipts'}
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
    recovery_state={key:deepcopy(getattr(chat,key,None)) for key in
                    ('reconstruction_provenance','recovery_pending_resume','recovery_resume_after')}
    retention_expiry=getattr(chat,'recovery_retention_expires_at',None)
    if isinstance(retention_expiry,(int,float)):
        recovery_state['retention_expires_at']=float(retention_expiry)
    retention_approval=getattr(chat,'recovery_retention_approved_at',None)
    if isinstance(retention_approval,(int,float)):
        recovery_state['retention_extension_approved_at']=float(retention_approval)
    if any(value not in (None,False) for value in recovery_state.values()):
        notes=state.get('developer_notes')
        if not isinstance(notes,dict):notes={}
        notes['_iam_sra_recovery_state']=recovery_state
        state['developer_notes']=notes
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
    legacy_snapshot=old_v1
    if old_v1:
        body['state']['conversation_focus'] = None
        body['state']['assessment_evidence_review'] = None
    if old_v1 or old_v2:
        body['state']['_screening_receipts']=[]
    body['schema_version']=SNAPSHOT
    for key in ('execution_turns','developer_notes','pending_question','advancement_messages','advancement_mode',
                'conversation_focus','assessment_evidence_review'):
        body['state'].setdefault(key, [] if key in {'execution_turns','advancement_messages'} else
                                 {} if key=='developer_notes' else False if key in {'advancement_mode','recovery_pending_resume'} else None)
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
    recovery_state=(chat.developer_notes or {}).get('_iam_sra_recovery_state',{})
    chat.reconstruction_provenance=deepcopy(recovery_state.get('reconstruction_provenance'))
    chat.recovery_pending_resume=bool(recovery_state.get('recovery_pending_resume',False))
    chat.recovery_resume_after=recovery_state.get('recovery_resume_after')
    chat.recovery_retention_expires_at=recovery_state.get('retention_expires_at')
    chat.recovery_retention_approved_at=recovery_state.get('retention_extension_approved_at')
    # Older snapshots did not carry receipts. Re-screen their committed
    # original messages once under the current policy before minting receipts;
    # subsequent assessment, validation and export can reuse the exact hashes.
    from ..privacy import screened_text_receipt, require_clean, VERSION as PRIVACY_VERSION
    stored=body['state'].get('_screening_receipts')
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
            if version == 2:
                db.executescript(Path(__file__).with_name('migrations').joinpath('003_recovery_claims.sql').read_text())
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
            db.execute('DELETE FROM fn_recovery_claim WHERE claimed_session_id=?',(sid,))
            db.execute('DELETE FROM fn_session WHERE id=?', (sid,))

    def load(self, ttl, max_age):
        now = time.time()
        with self._db() as db:
            db.execute('DELETE FROM fn_recovery_claim WHERE claimed_session_id IS NULL AND expires_at<=?',(now,))
            rows=db.execute('SELECT id,owner_hash,created_at,touched_at,session_version,body FROM fn_session').fetchall()
            expired=[]
            for sid,_,created,touched,_,raw in rows:
                try:
                    state=json.loads(raw).get('state',{})
                    notes=state.get('developer_notes') or {}
                    recovery=(notes.get('_iam_sra_recovery_state') or {})
                    override=recovery.get('retention_expires_at')
                except (TypeError,ValueError,AttributeError):
                    override=None
                if isinstance(override,(int,float)) and now<override:
                    continue
                if created<=now-max_age or touched<=now-ttl:
                    expired.append(sid)
            if expired:
                db.executemany('DELETE FROM fn_recovery_claim WHERE claimed_session_id=?',((sid,) for sid in expired))
                db.executemany('DELETE FROM fn_session WHERE id=?',((sid,) for sid in expired))
                rows=db.execute('SELECT id,owner_hash,created_at,touched_at,session_version,body FROM fn_session').fetchall()
        return [(sid, owner, created, touched, version, json.loads(body))
                for sid, owner, created, touched, version, body in rows]

    def retention_overrides(self):
        with self._db() as db:
            result={}
            for sid,raw in db.execute('SELECT id,body FROM fn_session'):
                try:
                    notes=(json.loads(raw).get('state',{}).get('developer_notes') or {})
                    value=(notes.get('_iam_sra_recovery_state') or {}).get('retention_expires_at')
                    if isinstance(value,(int,float)):
                        result[sid]=float(value)
                except (TypeError,ValueError,AttributeError):
                    continue
            return result

    def extend_recovery_sessions(self, original_session_ids, expires_at, *, approved_at=None):
        """Apply one atomic, time-limited retention extension to authorised recovered sessions."""
        original_session_ids=tuple(original_session_ids)
        if not original_session_ids or len(set(original_session_ids))!=len(original_session_ids):
            raise ValueError('Provide distinct authorised original session IDs.')
        approved_at=time.time() if approved_at is None else approved_at
        with self._db() as db:
            rows=db.execute('SELECT id,body FROM fn_session').fetchall()
            found={original_id:[] for original_id in original_session_ids}
            for sid,raw in rows:
                body=json.loads(raw)
                notes=(body.get('state',{}).get('developer_notes') or {})
                provenance=(notes.get('_iam_sra_recovery_state') or {}).get('reconstruction_provenance') or {}
                original_id=provenance.get('original_session_id')
                if original_id in found:
                    found[original_id].append(sid)
            if any(len(matches)!=1 for matches in found.values()):
                raise ValueError('Expected exactly one reconstructed session for each authorised original session.')
            for matches in found.values():
                sid=matches[0]
                raw=db.execute('SELECT body FROM fn_session WHERE id=?',(sid,)).fetchone()[0]
                body=json.loads(raw)
                state=body.setdefault('state',{})
                notes=state.setdefault('developer_notes',{})
                recovery=notes.setdefault('_iam_sra_recovery_state',{})
                recovery['retention_expires_at']=float(expires_at)
                recovery['retention_extension_approved_at']=float(approved_at)
                notes['_iam_sra_recovery_state']=recovery
                state['developer_notes']=notes
                body['state']=state
                db.execute('UPDATE fn_session SET body=? WHERE id=?',
                           (json.dumps(body,ensure_ascii=False,allow_nan=False),sid))
                db.execute('UPDATE fn_recovery_claim SET expires_at=? WHERE claimed_session_id=?',(expires_at,sid))
            return {original_id:matches[0] for original_id,matches in found.items()}

    def create_recovery_claim(self, token_hash, payload, expires_at):
        """Store a private unclaimed package without starting participant idle TTL."""
        source_key=sha256(payload['original_session_id'].encode()).hexdigest()
        with self._db() as db:
            db.execute('DELETE FROM fn_recovery_claim WHERE claimed_session_id IS NULL AND expires_at<=?',(time.time(),))
            try:
                db.execute('INSERT INTO fn_recovery_claim (token_hash,source_key,payload,created_at,expires_at) VALUES (?,?,?,?,?)',
                           (token_hash,source_key,json.dumps(payload, ensure_ascii=False, allow_nan=False),time.time(),expires_at))
            except sqlite3.IntegrityError:
                raise ValueError('This authorised export already has an active or claimed recovery.') from None

    def create_session_access_claim(self, token_hash, session_id, expires_at):
        """Issue a reusable, session-bound credential for a restored interview."""
        now=time.time()
        payload={'recovery_kind':'session_access','session_id':session_id}
        source_key=sha256(f'session-access:{session_id}:{token_hash}'.encode()).hexdigest()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            session_row=db.execute('SELECT created_at,touched_at,body FROM fn_session WHERE id=?',(session_id,)).fetchone()
            if session_row is None:
                raise ValueError('The recovery session is unavailable.')
            body=json.loads(session_row[2]); state=body.get('state',{})
            recovery_state=(state.get('developer_notes') or {}).get('_iam_sra_recovery_state') or {}
            provenance=recovery_state.get('reconstruction_provenance')
            if (state.get('withdrawn') or state.get('stage')=='ended' or
                    state.get('profile') not in {'citizen','organisational','technical'} or
                    body.get('pending') or body.get('preview') or body.get('retry') or
                    not isinstance(provenance,dict) or not provenance.get('original_session_id')):
                raise ValueError('The recovery session is not eligible for access-code issue.')
            for existing in db.execute('SELECT payload,expires_at FROM fn_recovery_claim WHERE claimed_at IS NULL OR payload<>\'{}\''):
                try: old=json.loads(existing[0])
                except (TypeError,ValueError):continue
                if (old.get('recovery_kind')=='session_access' and old.get('session_id')==session_id
                        and existing[1]>now):
                    raise ValueError('This session already has an active reusable access code.')
            try:
                db.execute('INSERT INTO fn_recovery_claim (token_hash,source_key,payload,created_at,expires_at) VALUES (?,?,?,?,?)',
                    (token_hash,source_key,json.dumps(payload,separators=(',',':')),now,expires_at))
            except sqlite3.IntegrityError:
                raise ValueError('This access credential already exists.') from None

    def rebind_session_owner(self, token_hash, session_id, owner, previous_owner, version, now=None):
        """Atomically let a reusable recovery code bind a browser to its existing session."""
        now=time.time() if now is None else now
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            claim=db.execute('SELECT payload,expires_at,claimed_session_id FROM fn_recovery_claim WHERE token_hash=?',(token_hash,)).fetchone()
            if claim is None or claim[1]<=now or claim[2] not in (None,session_id):return None
            try:payload=json.loads(claim[0])
            except (TypeError,ValueError):return None
            if payload!={'recovery_kind':'session_access','session_id':session_id}:return None
            record=db.execute('SELECT owner_hash,session_version,body FROM fn_session WHERE id=?',(session_id,)).fetchone()
            if record is None or record[0]!=previous_owner or record[1]!=version:return None
            body=json.loads(record[2])
            if body.get('pending') or body.get('preview') or body.get('retry'):return None
            next_version=version+1
            changed=db.execute('UPDATE fn_session SET owner_hash=?,updated_at=?,touched_at=?,session_version=? WHERE id=? AND owner_hash=? AND session_version=?',
                (owner,now,now,next_version,session_id,previous_owner,version)).rowcount
            if changed!=1:return None
            db.execute('UPDATE fn_recovery_claim SET claimed_at=?,claimed_session_id=? WHERE token_hash=?',
                (now,session_id,token_hash))
            return next_version

    def prune_recovery_claims(self, now=None):
        with self._db() as db:
            return db.execute('DELETE FROM fn_recovery_claim WHERE claimed_session_id IS NULL AND expires_at<=?',
                              (time.time() if now is None else now,)).rowcount

    def claim_recovery(self, token_hash):
        """Atomically consume one unexpired, unclaimed recovery credential."""
        now = time.time()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM fn_recovery_claim WHERE token_hash=? AND claimed_at IS NULL AND expires_at>?',
                             (token_hash, now)).fetchone()
            if row is None:
                return None
            changed = db.execute('UPDATE fn_recovery_claim SET claimed_at=? WHERE token_hash=? AND claimed_at IS NULL AND expires_at>?',
                                 (now, token_hash, now)).rowcount
            return json.loads(row[0]) if changed == 1 else None

    def recovery_claim_valid(self, token_hash):
        with self._db() as db:
            now=time.time()
            db.execute('DELETE FROM fn_recovery_claim WHERE claimed_session_id IS NULL AND expires_at<=?',(now,))
            row=db.execute('SELECT payload,claimed_at,expires_at FROM fn_recovery_claim WHERE token_hash=?',(token_hash,)).fetchone()
            if row is None or row[2]<=now:return False
            try:payload=json.loads(row[0])
            except (TypeError,ValueError):return False
            return payload.get('recovery_kind')=='session_access' or row[1] is None

    def recovery_payload(self, token_hash):
        with self._db() as db:
            now=time.time()
            db.execute('DELETE FROM fn_recovery_claim WHERE claimed_session_id IS NULL AND expires_at<=?',(now,))
            row=db.execute('SELECT payload,claimed_at,expires_at FROM fn_recovery_claim WHERE token_hash=?',(token_hash,)).fetchone()
        if row is None or row[2]<=now:return None
        try:payload=json.loads(row[0])
        except (TypeError,ValueError):return None
        if payload.get('recovery_kind')=='session_access' or row[1] is None:return payload
        return None

    def revoke_recovery_claim(self, token_hash):
        with self._db() as db:
            row=db.execute('SELECT payload,claimed_at FROM fn_recovery_claim WHERE token_hash=?',(token_hash,)).fetchone()
            if row is None:return False
            reusable=False
            try:reusable=json.loads(row[0]).get('recovery_kind')=='session_access'
            except (TypeError,ValueError):pass
            if row[1] is not None and not reusable:return False
            return db.execute('UPDATE fn_recovery_claim SET claimed_at=?,expires_at=?,payload="{}",source_key=NULL WHERE token_hash=?',
                              (time.time(),time.time(),token_hash)).rowcount==1

    def consume_recovery_and_save(self, token_hash, sid, owner, created, version, body):
        now=time.time()
        encoded=json.dumps(body,ensure_ascii=False,allow_nan=False)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            changed=db.execute('UPDATE fn_recovery_claim SET claimed_at=?,claimed_session_id=? WHERE token_hash=? AND claimed_at IS NULL AND expires_at>?',
                               (now,sid,token_hash,now)).rowcount
            if changed!=1:
                return False
            db.execute('UPDATE fn_recovery_claim SET payload="{}" WHERE token_hash=?',(token_hash,))
            db.execute('INSERT INTO fn_session (id,owner_hash,created_at,updated_at,touched_at,session_version,body) VALUES (?,?,?,?,?,?,?)',
                       (sid,owner,created,now,now,version,encoded))
            return True
