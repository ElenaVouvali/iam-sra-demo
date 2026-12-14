#!/usr/bin/env python3
"""Retry assessment stages for one saved synthetic FN session (no interview replay)."""
import argparse
import json
import os
from pathlib import Path
import stat
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


def load_token(runtime):
    path=runtime/'operator-secrets.json'
    if path.is_symlink():raise SystemExit('Refusing a symlinked operator-secrets.json.')
    info=path.stat()
    if info.st_mode & 0o077:raise SystemExit('operator-secrets.json must be owner-only (0600).')
    data=json.loads(path.read_text(encoding='utf-8'))
    token=data.get('IAM_CHAT_DEV_TRACE_TOKEN')
    if not isinstance(token,str) or len(token)<32:raise SystemExit('Developer trace token is missing or invalid.')
    return token


def call(base,token,path,body=None):
    data=None if body is None else json.dumps(body).encode()
    request=Request(base.rstrip('/')+path,data=data,method='POST' if data is not None else 'GET',
                    headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    try:
        with urlopen(request,timeout=15) as response:return json.loads(response.read())
    except HTTPError as exc:
        raise SystemExit(f'Developer API returned HTTP {exc.code} for {path}. No transcript or credential was printed.') from None
    except (URLError,TimeoutError,OSError,ValueError):
        raise SystemExit(f'Developer API request failed for {path}. Check the isolated local service and retry.') from None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api',default='http://127.0.0.1:18515')
    parser.add_argument('--runtime',type=Path,required=True,
                        help='Private runtime directory containing operator-secrets.json')
    parser.add_argument('--session-id',required=True,
                        help='Synthetic interview ID shown in the authenticated developer inspector')
    parser.add_argument('--timeout',type=int,default=900)
    parser.add_argument('--check-permissions',action='store_true',
                        help='Print effective per-stage approvals and source hashes; do not submit an assessment retry')
    args=parser.parse_args()
    if not args.api.startswith('http://127.0.0.1:'):
        raise SystemExit('Use the isolated loopback API only; this command does not target public services.')
    if not 30<=args.timeout<=1800:raise SystemExit('--timeout must be between 30 and 1800 seconds.')
    runtime=args.runtime.resolve()
    if not runtime.is_relative_to(Path('.runtime').resolve()):
        raise SystemExit('Keep the retry runtime under this checkout .runtime directory.')
    token=load_token(runtime)
    prefix='/v1/dev/sessions/'+args.session_id
    permissions=call(args.api,token,prefix+'/assessment-permissions')['permissions']
    before=call(args.api,token,prefix+'/assessment-result')['result']
    if before.get('profile') not in {'citizen','organisational','technical'}:
        raise SystemExit('The selected session does not have a supported assessment profile.')
    if args.check_permissions:
        safe={stage:{key:value for key,value in row.items()
                     if key!='sharing_explicitly_approved'}
              for stage,row in permissions.items()}
        print(json.dumps({'session_profile':before['profile'],'permissions':safe},indent=2))
        return 0 if all(permissions.get(stage,{}).get('allowed')
                        for stage in ('chat_evidence_review','chat_profile_match')) else 2
    for stage in ('chat_evidence_review','chat_profile_match'):
        if not permissions.get(stage,{}).get('allowed'):
            details=permissions.get(stage,{})
            print(json.dumps({'retry':'not_submitted','stage':stage,
                'approval_setting':details.get('approval_setting'),
                'required_source_hashes':details.get('required_source_hashes'),
                'hashes_configured':details.get('hashes_configured'),
                'message':'Resolve source/processing approval explicitly, restart only this isolated service, then retry.'},indent=2))
            return 2
    current=before.get('profile_result',{})
    retryable=(current.get('status')=='unavailable'
        or (before.get('assessment_evidence_review') or {}).get('status')=='unavailable'
        or any(row.get('status')=='unavailable' for row in before.get('indicator_statuses',[])))
    if not retryable:raise SystemExit('No assessment stage is unavailable; no retry was submitted.')
    submitted=call(args.api,token,prefix+'/assessment-retry',
                   {'expected_version':before['version'],'request_id':str(uuid4())})
    job_id=submitted['job_id']
    deadline=time.monotonic()+args.timeout
    while time.monotonic()<deadline:
        job=call(args.api,token,'/v1/dev/jobs/'+job_id)['job']
        if job['status'] in {'completed','failed','expired','cancelled'}:break
        time.sleep(1)
    else:raise SystemExit('Retry remains pending. Earlier answers were not resubmitted; inspect the developer job status.')
    result=call(args.api,token,prefix+'/assessment-result')['result']
    metrics=result.get('metrics',[])
    totals={key:sum(int(row.get(key) or 0) for row in metrics)
            for key in ('generation_calls','prompt_tokens','generated_tokens')}
    safe={'job_status':job['status'],'profile':result.get('profile'),'stage':result.get('stage'),
          'assessment_revision':result.get('assessment_revision'),
          'evidence_review_status':(result.get('assessment_evidence_review') or {}).get('status'),
          'profile_result':result.get('profile_result'),'indicator_statuses':result.get('indicator_statuses'),
          'retry_stage_metrics':metrics,'retry_totals':totals}
    print(json.dumps(safe,ensure_ascii=False,indent=2))
    return 0 if job['status']=='completed' else 1


if __name__=='__main__':raise SystemExit(main())
