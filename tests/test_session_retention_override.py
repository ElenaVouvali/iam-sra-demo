import json
import time

import pytest

from iam_sra.api.service import AssessmentService, Record
from iam_sra.api.session_repository import SessionRepository, owner_key


EVA='be32d90c-6a17-4eb0-b63b-10f9214c973a'
CHARITON='b4b5bbb6-b1a8-4c41-859f-62133bce39ca'


def seed_recovered(repo, original_id, recovered_id, *, created, touched, version=1):
    state={'developer_notes':{'_iam_sra_recovery_state':{
        'reconstruction_provenance':{'original_session_id':original_id}}}}
    body={'state':state}
    with repo._db() as db:
        db.execute('INSERT INTO fn_session(id,owner_hash,created_at,updated_at,touched_at,session_version,body) VALUES(?,?,?,?,?,?,?)',
            (recovered_id,owner_key('owner'),created,created,touched,version,json.dumps(body)))
        db.execute('INSERT INTO fn_recovery_claim(token_hash,source_key,payload,created_at,expires_at,claimed_at,claimed_session_id) VALUES(?,?,?,?,?,?,?)',
            ('hash-'+recovered_id,'key-'+recovered_id,json.dumps({'recovery_kind':'session_access','session_id':recovered_id}),created,created+500,created,recovered_id))


def test_retention_exception_preserves_original_times_and_extends_only_authorised_sessions(tmp_path):
    repo=SessionRepository(tmp_path/'sessions.sqlite')
    now=time.time()
    seed_recovered(repo,EVA,'eva-current',created=now-20_000,touched=now-20_000)
    seed_recovered(repo,CHARITON,'chariton-current',created=now-20_000,touched=now-20_000)
    seed_recovered(repo,'unrelated','other-current',created=now-20_000,touched=now-20_000)
    deadline=now+86_400

    matches=repo.extend_recovery_sessions([EVA,CHARITON],deadline,approved_at=now)

    assert matches=={EVA:'eva-current',CHARITON:'chariton-current'}
    with repo._db() as db:
        rows={sid:(created,touched) for sid,created,touched in db.execute(
            'SELECT id,created_at,touched_at FROM fn_session')}
        assert rows['eva-current']==(now-20_000,now-20_000)
        assert rows['chariton-current']==(now-20_000,now-20_000)
        assert db.execute('SELECT expires_at FROM fn_recovery_claim WHERE claimed_session_id=?',('eva-current',)).fetchone()[0]==deadline
        assert db.execute('SELECT expires_at FROM fn_recovery_claim WHERE claimed_session_id=?',('chariton-current',)).fetchone()[0]==deadline
        assert db.execute('SELECT expires_at FROM fn_recovery_claim WHERE claimed_session_id=?',('other-current',)).fetchone()[0]==now-19_500

    loaded=repo.load(ttl=3_600,max_age=14_400)
    assert {row[0] for row in loaded}=={'eva-current','chariton-current'}


def test_retention_deadline_is_enforced_by_live_service_clock():
    now=[100.0]
    service=object.__new__(AssessmentService)
    service.clock=lambda:now[0]
    service.session_ttl=10
    service.session_max_age=20
    record=Record('sid','owner',object(),created=0,touched=0,view={},retention_expires=105)
    assert not service._record_expired(record)
    now[0]=104.9
    assert not service._record_expired(record)
    now[0]=105
    assert service._record_expired(record)


def test_retention_extension_is_atomic_when_one_authorised_session_is_missing(tmp_path):
    repo=SessionRepository(tmp_path/'sessions.sqlite')
    now=time.time()
    seed_recovered(repo,EVA,'eva-current',created=now,touched=now)
    with pytest.raises(ValueError):
        repo.extend_recovery_sessions([EVA,CHARITON],now+100)
    assert repo.retention_overrides()=={}

