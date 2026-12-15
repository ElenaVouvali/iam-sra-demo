#!/usr/bin/env python3
"""Prepare one single-use recovery claim from a participant JSONL export.

Run only after recovery-code deployment and allocation approval. The plain
credential is written once to a new owner-only file and never printed.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from iam_sra.api.session_repository import SessionRepository
from iam_sra.interview_recovery import load_export,new_credential


def private_new_file(path):
    path=Path(path).expanduser()
    parent=path.parent.resolve()
    if parent.stat().st_mode & 0o077:
        raise ValueError('Credential directory must be owner-only (0700).')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    return path,fd


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--database',required=True)
    parser.add_argument('--export',required=True)
    parser.add_argument('--original-session-id',required=True)
    parser.add_argument('--resume-after-message-id',required=True)
    parser.add_argument('--credential-out',required=True)
    parser.add_argument('--expires-hours',type=float,default=24)
    parser.add_argument('--revoke-credential-file')
    args=parser.parse_args()
    repository=SessionRepository(args.database)
    if args.revoke_credential_file:
        token=Path(args.revoke_credential_file).read_text(encoding='utf-8').strip()
        from hashlib import sha256
        revoked=repository.revoke_recovery_claim(sha256(token.encode()).hexdigest())
        print(json.dumps({'revoked':revoked}))
        return
    if not 1<=args.expires_hours<=72:
        parser.error('--expires-hours must be from 1 to 72.')
    payload=load_export(args.export,expected_session_id=args.original_session_id,
                        resume_after_id=args.resume_after_message_id)
    payload['recovery_record_id']=str(uuid.uuid4())
    token,digest=new_credential()
    path,fd=private_new_file(args.credential_out)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            stream.write(token+'\n')
            stream.flush();os.fsync(stream.fileno())
        repository.create_recovery_claim(digest,payload,time.time()+args.expires_hours*3600)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print(json.dumps({
        'recovery_record_id':payload['recovery_record_id'],
        'original_session_id':args.original_session_id,
        'export_sha256':payload['export_sha256'],
        'preserved_messages':payload['source_message_count'],
        'preserved_question_feedback':payload['feedback_count'],
        'resume_after_message_id':payload['resume_after_id'],
        'credential_file':str(path),
        'credential_mode':oct(stat.S_IMODE(path.stat().st_mode)),
        'claim_expires_at_utc':datetime.fromtimestamp(time.time()+args.expires_hours*3600,timezone.utc).isoformat(),
        'idle_retention_begins':'only after successful participant claim',
    },ensure_ascii=False))


if __name__=='__main__':
    main()
