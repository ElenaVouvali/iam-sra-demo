#!/usr/bin/env python3
"""Issue a reusable, expiring credential for one already reconstructed session.

The credential is a bearer secret. Its plaintext is written once to a new
owner-only file; only its hash and the bound session ID are stored in SQLite.
Each use transfers that session's browser ownership to the browser claiming it.
Reissue or revoke only through reviewed operator-controlled commands.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from iam_sra.api.session_repository import SessionRepository
from iam_sra.interview_recovery import new_credential


def private_new_file(path):
    path=Path(path).expanduser()
    parent=path.parent.resolve()
    if parent.stat().st_mode & 0o077:
        raise ValueError('Credential directory must be owner-only (0700).')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    return path,fd


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',required=True)
    parser.add_argument('--session-id',required=True)
    parser.add_argument('--credential-out',required=True)
    parser.add_argument('--expires-hours',type=float,default=24)
    args=parser.parse_args()
    if not 1<=args.expires_hours<=72:
        parser.error('--expires-hours must be from 1 to 72.')
    repository=SessionRepository(args.database)
    token,digest=new_credential()
    path,fd=private_new_file(args.credential_out)
    expiry=time.time()+args.expires_hours*3600
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            stream.write(token+'\n');stream.flush();os.fsync(stream.fileno())
        repository.create_session_access_claim(digest,args.session_id,expiry)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print(json.dumps({'session_id':args.session_id,'credential_file':str(path),
        'credential_mode':oct(stat.S_IMODE(path.stat().st_mode)),
        'expires_at_utc':datetime.fromtimestamp(expiry,timezone.utc).isoformat(),
        'reuse':'allowed until expiry or operator revocation',
        'ownership':'each successful claim binds the session to that browser; using another browser rebinds access'}))


if __name__=='__main__':
    main()
