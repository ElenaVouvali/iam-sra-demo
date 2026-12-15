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
      str(ROOT.parent/'iam-sraa-minimal-interviewer/.runtime/partner-testing/usage.sqlite'),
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
              'IAM_LLM_DAILY_TOKEN_LIMIT','IAM_LLM_RPM','IAM_LLM_TPM','IAM_LLM_CANDIDATE_BUDGET_ID',
              'IAM_LLM_CANDIDATE_MAX_REQUESTS','IAM_LLM_CANDIDATE_MAX_RESERVED_UNITS',
              'IAM_LLM_CANDIDATE_MAX_USD','IAM_LLM_CANDIDATE_MAX_INPUT_USD_PER_MILLION',
              'IAM_LLM_CANDIDATE_MAX_OUTPUT_USD_PER_MILLION']
    if any(not env.get(k) for k in required):raise SystemExit('Authorised candidate/shared ceilings are incomplete; no defaults substituted.')
    if env.get('IAM_OPENAI_MODEL')!='gpt-5.6-sol' or env.get('IAM_LLM_PROVIDER')!='openai':raise SystemExit('The authorised candidate model differs.')
    if env.get('IAM_LLM_USAGE_JOURNAL')!=ARGS[-3]:raise SystemExit('The existing shared journal differs.')
    if env.get('IAM_HOSTED_USAGE_MODE')!='synthetic_private':raise SystemExit('Provider sharing must remain disabled.')
    os.environ.update(env)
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
