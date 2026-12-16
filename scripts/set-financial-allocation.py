#!/usr/bin/env python3
"""Read or increase a live inference allocation without restarting the API."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import time


def owned_journal(value):
    path=Path(value).expanduser()
    if path.is_symlink() or not path.is_file():raise SystemExit('Usage journal must be an existing regular file.')
    if path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o077:
        raise SystemExit('Usage journal must be owner-only.')
    return path


def assessment_holds(db, allocation, per_session):
    stages=('chat_evidence_review','chat_profile_match','fn_indicator_batch')
    total=0.0
    for (identity,) in db.execute("SELECT interview FROM active_interview_holds WHERE allocation=? AND status='active'",(allocation,)):
        used=db.execute('''SELECT COALESCE(SUM(COALESCE(actual_usd,reserved_usd)),0)
            FROM financial_reservations WHERE allocation=? AND interview=? AND stage IN (?,?,?)''',
            (allocation,identity,*stages)).fetchone()[0]
        total+=max(0.0,float(per_session)-float(used))
    return total


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal',required=True)
    parser.add_argument('--allocation',required=True)
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--status',action='store_true')
    action.add_argument('--increase-budget-usd',type=float)
    parser.add_argument('--approve',action='store_true',help='Confirm an authorised increase to the existing allocation.')
    args=parser.parse_args()
    if args.increase_budget_usd is not None and (not args.approve or args.increase_budget_usd<=0):
        raise SystemExit('Budget increases require --approve and a positive amount.')
    path=owned_journal(args.journal)
    with sqlite3.connect(path,timeout=5,isolation_level=None) as db:
        db.execute('BEGIN IMMEDIATE')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'financial_allocations','financial_reservations','active_interview_holds'}<=tables:
            db.execute('ROLLBACK');raise SystemExit('This journal has no configured financial allocation.')
        row=db.execute('SELECT budget_usd,baseline_usd,assessment_reserve_usd,active_interview_reserve_usd,warning_threshold_usd,updated_at FROM financial_allocations WHERE allocation=?',(args.allocation,)).fetchone()
        if not row:
            db.execute('ROLLBACK');raise SystemExit('Allocation was not found.')
        budget,baseline,assessment,active_reserve,warning,updated=row
        spent=db.execute('SELECT COALESCE(SUM(COALESCE(actual_usd,reserved_usd)),0) FROM financial_reservations WHERE allocation=?',(args.allocation,)).fetchone()[0]
        holds=db.execute("SELECT COALESCE(SUM(held_usd),0) FROM active_interview_holds WHERE allocation=? AND status='active'",(args.allocation,)).fetchone()[0]
        active_count=db.execute("SELECT COUNT(*) FROM active_interview_holds WHERE allocation=? AND status='active'",(args.allocation,)).fetchone()[0]
        protected_assessments=assessment_holds(db,args.allocation,assessment)
        if args.status:
            db.execute('ROLLBACK')
            print(json.dumps({'allocation':args.allocation,'budget_usd':budget,'historical_baseline_usd':baseline,
                'reserved_or_actual_usd':spent,'remaining_usd':max(0,budget-baseline-spent),
                'assessment_reserve_usd':assessment,'active_interview_reserve_usd':active_reserve,
                'active_interviews':active_count,'assessment_capacity_held_usd':protected_assessments,
                'active_interview_holds_usd':holds,
                'available_for_new_interviews_usd':max(0,budget-baseline-spent-holds-protected_assessments-active_reserve-assessment),
                'warning_threshold_usd':warning,'updated_at':updated},sort_keys=True))
            return
        new_budget=args.increase_budget_usd
        if new_budget<=budget:
            db.execute('ROLLBACK');raise SystemExit('Only increases are supported; usage history and current allocation are preserved.')
        if new_budget+1e-12<baseline+spent+holds+protected_assessments:
            db.execute('ROLLBACK');raise SystemExit('Increase would not cover existing reservations and protected assessment/active-session reserves.')
        db.execute('UPDATE financial_allocations SET budget_usd=?,updated_at=? WHERE allocation=?',(new_budget,time.time(),args.allocation))
        db.execute('COMMIT')
    print(json.dumps({'allocation':args.allocation,'budget_usd':new_budget,'previous_budget_usd':budget,
        'remaining_usd':max(0,new_budget-baseline-spent),'usage_history_reset':False},sort_keys=True))


if __name__=='__main__':main()
