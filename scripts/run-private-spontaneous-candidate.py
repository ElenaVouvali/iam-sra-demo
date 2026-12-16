#!/usr/bin/env python3
"""Load owner-only candidate configuration and reuse the existing launcher.

Does not stop services, create a tunnel, rotate credentials or raise budgets.
"""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=ROOT/'.runtime/partner-candidate'
ARGS=['scripts/start-observable-assistant.py','--mode','openai','--authorise-hosted',
      '--profile','full','--full-debug','--api-port','18614','--ui-port','15614',
      '--runtime','.runtime/partner-candidate','--usage-journal',
      str(RUNTIME/'usage-private.sqlite'),
      '--approve-profile-scoring','all']


def private(path):
    info=path.stat()
    if path.is_symlink() or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise SystemExit('Candidate configuration and operator credentials must be owner-only regular files.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    config=RUNTIME/'refined-environment.json';private(config)
    operator=RUNTIME/'operator-secrets.json';private(operator)
    env=json.loads(config.read_text())
    keys=json.loads(operator.read_text())
    if not all(env.get(k)==v for k,v in keys.items()):raise SystemExit('Candidate credentials differ; no credentials generated.')
    required=['IAM_LLM_MAX_OUTPUT_TOKENS','IAM_HOSTED_TURN_MAX_OUTPUT','IAM_LLM_MAX_REQUESTS','IAM_LLM_MAX_INTERVIEW_REQUESTS','IAM_LLM_TEST_TOKEN_BUDGET',
              'IAM_LLM_DAILY_TOKEN_LIMIT','IAM_LLM_RPM','IAM_LLM_TPM','IAM_LLM_FINANCIAL_BUDGET_USD',
              'IAM_LLM_FINANCIAL_BASELINE_USD','IAM_LLM_FINANCIAL_ALLOCATION','IAM_LLM_ASSESSMENT_RESERVE_USD',
              'IAM_LLM_ACTIVE_INTERVIEW_RESERVE_USD','IAM_LLM_FINANCIAL_WARNING_USD',
              'IAM_LLM_INPUT_USD_PER_MILLION_TOKENS','IAM_LLM_OUTPUT_USD_PER_MILLION_TOKENS','TLDEXTRACT_CACHE']
    if any(k not in env or env[k] is None or str(env[k])=='' for k in required):
        raise SystemExit('Authorised financial allocation, privacy cache and rate settings are incomplete; no defaults substituted.')
    if any(str(env[k]).casefold() not in {'0','disabled','unlimited'} for k in
           ('IAM_LLM_MAX_REQUESTS','IAM_LLM_MAX_INTERVIEW_REQUESTS','IAM_LLM_TEST_TOKEN_BUDGET','IAM_LLM_DAILY_TOKEN_LIMIT')):
        raise SystemExit('Cumulative request and token ceilings must be disabled under financial admission.')
    if float(env['IAM_LLM_FINANCIAL_BUDGET_USD'])<=float(env['IAM_LLM_FINANCIAL_BASELINE_USD']):
        raise SystemExit('The authorised remaining financial allocation must be positive.')
    if float(env['IAM_LLM_ASSESSMENT_RESERVE_USD'])<=0 or float(env['IAM_LLM_FINANCIAL_WARNING_USD'])<=0:
        raise SystemExit('Assessment reserve and early financial warning must be configured.')
    if env.get('IAM_OPENAI_MODEL')!='gpt-5.6-sol' or env.get('IAM_LLM_PROVIDER')!='openai':raise SystemExit('The authorised candidate model differs.')
    if env.get('IAM_LLM_USAGE_JOURNAL')!=ARGS[-3]:raise SystemExit('The isolated private usage journal differs.')
    if env.get('IAM_HOSTED_USAGE_MODE')!='synthetic_private':raise SystemExit('Provider sharing must remain disabled.')
    os.environ.update(env)
    os.environ['PYTHONPATH']=str(ROOT/'src')
    sys.path.insert(0,str(ROOT/'src'))
    from iam_sra.privacy import VERSION,CANDIDATE_VERSION
    if VERSION!=CANDIDATE_VERSION:raise SystemExit('Explicit private synthetic privacy policy required; no broad-screen fallback for this candidate.')
    from iam_sra.fn_interview import topic_guidance_allowed
    from types import SimpleNamespace
    provider=SimpleNamespace(name='openai',usage_mode='synthetic_private')
    if not all(topic_guidance_allowed(profile,'short',provider) for profile in ['citizen','organisational','technical']):
        raise SystemExit('Explicit topic-processing approval/source hashes are missing.')
    if args.check:
        print('Private candidate configuration verified; no inference or process changes.')
        return
    os.chdir(ROOT)
    os.execve(sys.executable,[sys.executable,*ARGS],env)


if __name__=='__main__':main()
