#!/usr/bin/env python3
"""Private candidate preflight; fabricated examples only, no raw text in reports."""
import argparse,json,os,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--environment',type=Path,required=True);a=p.parse_args()
if a.environment.is_symlink() or a.environment.stat().st_mode & 0o077:raise SystemExit('Environment must be owner-only')
os.environ.update(json.loads(a.environment.read_text()));sys.path.insert(0,str(root/'src'))
from iam_sra.privacy import VERSION,CANDIDATE_VERSION,require_clean,PrivacyError,screened_text_receipt
if VERSION!=CANDIDATE_VERSION:raise SystemExit('Explicit scoped candidate policy required')
passed=[]
for label,text,protected in [('PUMPS','do you know what PUMPS is?',False),('pumps','do you know what pumps is?',False),('medical logistics','Blood and laboratory samples need reliable transport.',False),('email','Email me at alice@example.org',True),('address','I live at 42 Example Street.',True),('secret','my password is synthetic-password',True),('patient','patient ID is P-123',True)]:
 try:
  require_clean(text);actual=False
  assert screened_text_receipt(text).startswith(CANDIDATE_VERSION+':')
 except PrivacyError as error:
  actual=True;assert error.preview is None
 passed.append(actual==protected)
print(json.dumps({'policy':VERSION,'status':'passed' if all(passed) else 'failed','cases':len(passed),'hosted_calls':0,'rewritten_previews':0}))
raise SystemExit(0 if all(passed) else 1)
