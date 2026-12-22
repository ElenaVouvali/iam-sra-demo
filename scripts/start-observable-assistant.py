#!/usr/bin/env python3
"""Owns only a new loopback API/UI pair; never starts/stops a GPU or public tunnel."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]

def usage_journal_path(runtime, configured, environ):
    """Use an existing shared journal only with the caller's explicit limits."""
    path=runtime/'usage.sqlite'
    if not configured:return path
    path=Path(configured).expanduser()
    if path.is_symlink() or not path.is_file():raise ValueError('Shared usage journal must already exist as a regular file.')
    if path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o077:raise ValueError('Shared usage journal must be owner-only.')
    required=('IAM_LLM_TEST_TOKEN_BUDGET','IAM_LLM_DAILY_TOKEN_LIMIT','IAM_LLM_MAX_REQUESTS','IAM_LLM_MAX_INTERVIEW_REQUESTS')
    if any(not environ.get(name) for name in required):raise ValueError('Shared usage journal requires the existing authorised aggregate limits to be configured explicitly.')
    return path.resolve()


def privacy_cache_path(runtime):
    """Keep tldextract's public-suffix cache writable in this private runtime."""
    path=runtime/'tldextract-cache'
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError('Privacy cache directory must be a private owner-only directory.')
    return path

def write(path,value):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as stream:json.dump(value,stream)


def studio_remote_approval(*, methodology_studio, mode, authorise_hosted,
                           authorise_studio_remote):
    """Resolve the explicit operator gate without granting source permissions."""
    hosted = mode in {'openai', 'anthropic'}
    if authorise_studio_remote and not methodology_studio:
        raise ValueError('--authorise-studio-remote requires --methodology-studio.')
    if authorise_studio_remote and (not hosted or not authorise_hosted):
        raise ValueError('--authorise-studio-remote also requires hosted mode and --authorise-hosted.')
    if methodology_studio and hosted and not authorise_studio_remote:
        raise ValueError('Hosted Methodology Studio requires explicit --authorise-studio-remote approval.')
    return bool(methodology_studio and hosted and authorise_hosted and authorise_studio_remote)


def developer_trace_enabled(full_debug):
    """Keep developer routes absent from ordinary and public partner runs."""
    return '1' if full_debug else '0'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=['mock','openai','anthropic','local'],default='mock')
    p.add_argument('--authorise-hosted',action='store_true')
    p.add_argument('--authorise-studio-remote',action='store_true',
                   help='Explicitly approve sending editable Studio methodology to the hosted provider. Source and profile permissions remain separate.')
    p.add_argument('--approve-studio-roadmap',choices=['citizen','organisational','technical'],action='append',default=[],
                   help='Operator-approved profile roadmap scope for hosted Studio interviews. Repeat per authorised profile.')
    p.add_argument('--approve-studio-source',action='append',default=[],
                   help='Operator-approved original source SHA-256 for hosted Studio retrieval. Repeat per reviewed source.')
    p.add_argument('--approve-profile-scoring',choices=['citizen','organisational','technical','all'],action='append',default=[],
                   help='Explicitly approve hosted profile scoring for this synthetic run. Required source hashes and institutional permissions remain separate.')
    p.add_argument('--full-debug',action='store_true')
    p.add_argument('--methodology-studio',action='store_true',help='Enable the isolated owner-only Methodology Studio and its private database.')
    p.add_argument('--profile',choices=['smoke','full'],default='smoke')
    p.add_argument('--api-port',type=int,default=18510);p.add_argument('--ui-port',type=int,default=15510)
    p.add_argument('--runtime',default='.runtime/observable-first')
    p.add_argument('--usage-journal',help='Reuse an existing owner-only aggregate usage journal; requires explicit existing budget limits in the environment.')
    p.add_argument('--check-only',action='store_true')
    a=p.parse_args()
    try:
        studio_remote_approved=studio_remote_approval(
            methodology_studio=a.methodology_studio, mode=a.mode,
            authorise_hosted=a.authorise_hosted,
            authorise_studio_remote=a.authorise_studio_remote)
    except ValueError as exc:
        p.error(str(exc))
    if a.approve_studio_roadmap and (not a.methodology_studio or not studio_remote_approved):
        p.error('--approve-studio-roadmap requires the hosted Studio remote-processing approval.')
    if a.approve_studio_source and (not a.methodology_studio or not studio_remote_approved):
        p.error('--approve-studio-source requires the hosted Studio remote-processing approval.')
    if any(not re.fullmatch(r'[0-9a-f]{64}', value) for value in a.approve_studio_source):
        p.error('--approve-studio-source requires a lowercase SHA-256 digest.')
    runtime=(ROOT/a.runtime).resolve()
    if not runtime.is_relative_to(ROOT/'.runtime'):p.error('Keep runtime state in this worktree .runtime directory.')
    runtime.mkdir(parents=True,exist_ok=True,mode=0o700)
    if runtime.stat().st_mode & 0o077:p.error('Runtime directory must be private (0700). Choose a new directory or fix its permissions.')
    try:privacy_cache=privacy_cache_path(runtime)
    except ValueError as exc:p.error(str(exc))
    try:usage_journal=usage_journal_path(runtime,a.usage_journal,os.environ)
    except ValueError as exc:p.error(str(exc))
    if a.api_port==a.ui_port:p.error('API and UI ports must differ.')
    for port in (a.api_port,a.ui_port):
        if not 1024<=port<=65535:p.error('Invalid unprivileged port.')
        with socket.socket() as sock:
            try:sock.bind(('127.0.0.1',port))
            except OSError:p.error(f'Port {port} is occupied. No existing service was stopped.')
    if not (ROOT/'app/dist/index.html').is_file():p.error('Build the frontend first; see the launch guide.')
    sdk={'openai':'openai','anthropic':'anthropic'}.get(a.mode)
    if sdk:
        if not a.authorise_hosted:p.error('Hosted mode requires --authorise-hosted. Requests may incur charges.')
        if not importlib.util.find_spec(sdk):p.error(f'Install the optional {sdk} SDK in a separate CPU/API environment.')
        if not os.getenv('OPENAI_API_KEY' if sdk=='openai' else 'ANTHROPIC_API_KEY'):p.error('Load your project API credential privately.')
        if not os.getenv('IAM_OPENAI_MODEL' if sdk=='openai' else 'IAM_ANTHROPIC_MODEL'):p.error('Configure the exact authorised model; no automatic substitution.')
    if a.mode=='local' and not os.getenv('IAM_BASE_URL'):p.error('Configure a separately verified authorised local endpoint; this launcher never starts it.')
    sys.path.insert(0,str(ROOT/'src'))
    from iam_sra.natural_turn import NaturalTurn
    schema_size=len(json.dumps(NaturalTurn.model_json_schema()).encode())
    representative=schema_size+len((ROOT/'prompts/fn-interviewer-v2.txt').read_bytes())+12000+2400
    # 38 natural + 6 scoring + 38 critical + 6 audits + 10 retrieval + 3 repair = 101,
    # bounded to 120 attempts. Reservations are byte-based upper bounds, not tokens.
    maximum=6 if a.profile=='smoke' else 120
    reservation=representative*maximum*2
    summary={'provider':a.mode,'model':os.getenv('IAM_OPENAI_MODEL') if a.mode=='openai' else os.getenv('IAM_ANTHROPIC_MODEL') if a.mode=='anthropic' else 'configured local' if a.mode=='local' else 'scripted',
        'synthetic':True,'trace_detail':'full_synthetic' if a.full_debug else 'metadata',
        'request_ceiling':maximum,'representative_reservation_bytes_plus_output':representative,
        'conservative_reservation_ceiling':reservation,'estimate_limit':'Not provider tokenisation, available quota or a free-use guarantee.',
        'scoring_sources':'Not enabled by this launcher. Existing explicit source approvals still required.',
        'chat':f'http://127.0.0.1:{a.ui_port}/chat','inspector':f'http://127.0.0.1:{a.ui_port}/dev/chat'}
    print(json.dumps(summary,indent=2),flush=True)
    if a.check_only:return
    secrets_path=runtime/'operator-secrets.json'
    if secrets_path.exists():
        if secrets_path.is_symlink() or secrets_path.stat().st_mode & 0o077:p.error('Operator secrets file must be owner-only.')
        keys=json.loads(secrets_path.read_text())
    else:
        keys={name:secrets.token_urlsafe(40) for name in ('IAM_SRA_API_SECRET','IAM_SRA_SYNTHETIC_ACCESS_TOKEN','IAM_CHAT_DEV_TRACE_TOKEN')}
    credentials_updated = False
    if a.methodology_studio and 'IAM_SRA_STUDIO_TOKEN' not in keys:
        keys['IAM_SRA_STUDIO_TOKEN']=secrets.token_urlsafe(40)
        credentials_updated = True
    if a.methodology_studio and keys.get('IAM_SRA_STUDIO_TOKEN') == keys.get('IAM_SRA_SYNTHETIC_ACCESS_TOKEN'):
        p.error('Studio and interview credentials must be distinct.')
        write(secrets_path,keys)
    if len(set(keys.values()))!=len(keys) or any(len(v)<32 for v in keys.values()):p.error('Use distinct strong credentials.')
    if credentials_updated:write(secrets_path,keys)
    env={**os.environ,**keys,'PYTHONPATH':str(ROOT/'src'),'IAM_LLM_PROVIDER':a.mode,
        'IAM_CHAT_ENV':'development','IAM_CHAT_DEV_TRACE_ENABLED':developer_trace_enabled(a.full_debug),
        'IAM_CHAT_DEV_TRACE_DETAIL':'full_synthetic' if a.full_debug else 'metadata',
        'IAM_CHAT_SYNTHETIC_REHEARSAL':'1','IAM_SRA_HOSTED_SYNTHETIC_OPT_IN':'1',
        'IAM_SRA_ON_DEMAND_GPU':'0','IAM_SRA_ARCHITECTURE_V2':'1','IAM_CHAT_INTERVIEW_STRATEGY':'model_led_fn',
        'IAM_SRA_API_HOST':'127.0.0.1','HOST':'127.0.0.1','IAM_SRA_API_PORT':str(a.api_port),
        'IAM_SRA_UI_PORT':str(a.ui_port),'IAM_SRA_API_TARGET':f'http://127.0.0.1:{a.api_port}',
        'IAM_SRA_ALLOWED_ORIGINS':os.getenv(
            'IAM_SRA_ALLOWED_ORIGINS',
            f'http://127.0.0.1:{a.ui_port}'),
        'IAM_SRA_SESSION_DB':str(runtime/'sessions.sqlite'),'IAM_LLM_USAGE_JOURNAL':str(usage_journal)}
    if a.methodology_studio:
        env.update({'IAM_SRA_STUDIO_ENABLED':'1','IAM_SRA_STUDIO_DB':str(runtime/'methodology.sqlite'),
                    'IAM_SRA_STUDIO_REMOTE_APPROVED':'1' if studio_remote_approved else '0',
                    'IAM_SRA_STUDIO_REMOTE_APPROVED_PROFILES':','.join(sorted(set(a.approve_studio_roadmap))),
                    'IAM_SRA_STUDIO_REMOTE_APPROVED_SOURCE_SHA256':','.join(sorted(set(a.approve_studio_source)))})
    env['TLDEXTRACT_CACHE']=str(privacy_cache)
    approved=set(a.approve_profile_scoring)
    if 'all' in approved:approved.update({'citizen','organisational','technical'})
    for profile,variable in {'citizen':'IAM_REMOTE_CITIZEN_SCORING_APPROVED',
                             'organisational':'IAM_REMOTE_ORGANISATIONAL_SCORING_APPROVED',
                             'technical':'IAM_REMOTE_TECHNICAL_SCORING_APPROVED'}.items():
        if profile in approved:env[variable]='1'
    for key,value in {'IAM_LLM_MAX_REQUESTS':maximum,'IAM_LLM_MAX_INTERVIEW_REQUESTS':maximum,
        'IAM_LLM_TEST_TOKEN_BUDGET':reservation,'IAM_LLM_DAILY_TOKEN_LIMIT':reservation,
        'IAM_LLM_MAX_OUTPUT_TOKENS':2400,'IAM_HOSTED_TURN_MAX_OUTPUT':2400,
        'IAM_LLM_RPM':12,'IAM_LLM_TPM':representative*4}.items():env.setdefault(key,str(value))
    if a.mode in {'openai','anthropic'}:env.setdefault('IAM_HOSTED_USAGE_MODE','synthetic_private')
    print(f'Operator credentials are in {secrets_path}. Open privately; never use a provider API key in the browser.',flush=True)
    children=[];logs=[]
    try:
        for name,cmd,cwd in [('api',[sys.executable,'-m','gunicorn','--config','configs/gunicorn_api.py','iam_sra.api:create_app()'],ROOT),
                             ('ui',[sys.executable,'serve_app.py'],ROOT/'app')]:
            fd=os.open(runtime/f'{name}.log',os.O_CREAT|os.O_APPEND|os.O_WRONLY|os.O_NOFOLLOW,0o600)
            log=os.fdopen(fd,'a');logs.append(log)
            children.append(subprocess.Popen(cmd,cwd=cwd,env=env,stdout=log,stderr=log))
        write(runtime/'owned-processes.json',{'launcher_pid':os.getpid(),'children':[c.pid for c in children]})
        print('Ctrl+C here stops only these two child services. No GPU service is owned by this launcher.',flush=True)
        while all(child.poll() is None for child in children):time.sleep(.5)
        raise SystemExit('A child exited; inspect the private runtime logs. Existing services were not changed.')
    except KeyboardInterrupt:pass
    finally:
        for child in children:
            if child.poll() is None:child.terminate()
        for child in children:
            try:child.wait(timeout=10)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        for log in logs:log.close()
if __name__=='__main__':main()
