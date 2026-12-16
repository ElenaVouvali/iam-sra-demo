#!/usr/bin/env python3
"""Extend only Eva and Chariton's recovered sessions through a chosen Athens date."""
import argparse
from datetime import datetime, time, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from iam_sra.api.session_repository import SessionRepository

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',required=True)
    parser.add_argument('--through-date',required=True,help='Local date in YYYY-MM-DD format; expiry is end of that day in Europe/Athens.')
    parser.add_argument('--original-session-id',nargs='+',required=True,
                        help='Original session IDs already authorised for recovery; every ID must match exactly one reconstructed record.')
    args=parser.parse_args()
    zone=ZoneInfo('Europe/Athens')
    day=datetime.strptime(args.through_date,'%Y-%m-%d').date()
    deadline=datetime.combine(day,time(23,59,59),tzinfo=zone).astimezone(timezone.utc)
    if deadline<=datetime.now(timezone.utc):
        parser.error('Deadline must be in the future.')
    repo=SessionRepository(args.database)
    matches=repo.extend_recovery_sessions(args.original_session_id,deadline.timestamp())
    print(f'Extended {len(matches)} authorised recovered session(s); participant codes and session retention expire {deadline.astimezone(zone).isoformat()}.')

if __name__=='__main__':
    main()
