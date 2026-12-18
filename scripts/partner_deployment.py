#!/usr/bin/env python3
"""Controlled liono partner deployment. Never invokes inference or manages ngrok."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import secrets
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import urllib.error
import urllib.request

ROOT = Path.home() / 'IAM_CC/iam-sraa-minimal-interviewer'
RUNTIME = ROOT / '.runtime/partner-testing'
OPS = RUNTIME / 'deployment'
PYTHON = ROOT.parent / 'iam-sra-observable-assistant/.runtime/hosted-python/bin/python'
NODE = ROOT.parent / '.tools/node-v22.23.5/bin'
ORIGIN = 'https://fiona-postallantoic-botchily.ngrok-free.dev'
BRANCH = 'feat/iam-sraa-minimal-interviewer'
POLICY_TRANSITION_BASE = 'a21e2d220aa20a21823c7aa6b8e142789d823ec5'
# Exact patch fingerprints for reviewed natural-turn transitions, including the
# source-mapped interview wording, policy version, and compatible snapshot
# migration. The registered scales, DB schema and launcher remain guarded.
POLICY_TRANSITION_PATCHES = {
    'fn-natural-turn-3.5.0':'6a46b0d6204f6d6c7445dec927fdb7594f7fde51cb00e768ecf32d2283065be2',
    'fn-natural-turn-3.6.0':'cb64a4dea51a478cea42e9f9dceee022bb2aef87fe70a2cc1561146fac08092b',
}
LAUNCH = ['scripts/start-observable-assistant.py', '--mode', 'openai', '--authorise-hosted',
          '--profile', 'full', '--full-debug', '--api-port', '18525', '--ui-port', '15525',
          '--runtime', '.runtime/partner-testing', '--approve-profile-scoring', 'all']


def require(value, message):
    if not value:
        raise RuntimeError(message)


def run(args, cwd=ROOT, env=None, capture=True):
    try:
        return subprocess.check_output(args, cwd=cwd, env=env, text=True, stderr=subprocess.PIPE).strip() if capture else subprocess.run(args, cwd=cwd, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        if OPS.is_dir():
            fd=os.open(OPS / 'last-command-error.log', os.O_CREAT|os.O_WRONLY|os.O_TRUNC|os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd,'wb') as stream:
                stream.write(error.stderr.encode() if isinstance(error.stderr,str) else error.stderr or b'')
        raise RuntimeError(f'Local command {Path(args[0]).name} failed (exit {error.returncode}); inspect private deployment/last-command-error.log') from None


def git(*args):
    return run(['git', *args])


def private(path):
    require(path.exists() and not path.is_symlink() and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077, f'Expected owner-only file/directory: {path.name}')


def write(path, value):
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream)


def read_env(pid):
    return dict(row.split('=', 1) for row in (Path('/proc') / str(pid) / 'environ').read_text().split('\0') if '=' in row)


def identity(pid, expected, cwd):
    proc = Path('/proc') / str(pid)
    require((proc / 'cwd').resolve() == cwd, 'Owned process has unexpected working directory')
    args = (proc / 'cmdline').read_text().split('\0')[:-1]
    require(args == expected, 'Owned process command differs from verified launcher')
    return (proc / 'stat').read_text().split()[21]


def owned():
    value = json.loads((RUNTIME / 'owned-processes.json').read_text())
    pid, children = value['launcher_pid'], value['children']
    if not Path(f'/proc/{pid}').exists():
        raise FileNotFoundError('Recorded launcher has exited')
    require(len(children) == 2, 'Expected exactly two launcher-owned children')
    stamps = {pid: identity(pid, [str(PYTHON), *LAUNCH], ROOT)}
    for child, args, cwd in [(children[0], [str(PYTHON), '-m', 'gunicorn', '--config', 'configs/gunicorn_api.py', 'iam_sra.api:create_app()'], ROOT),
                             (children[1], [str(PYTHON), 'serve_app.py'], ROOT / 'app')]:
        stamps[child] = identity(child, args, cwd)
        status = (Path('/proc') / str(child) / 'status').read_text()
        require(int(next(row.split()[1] for row in status.splitlines() if row.startswith('PPid:'))) == pid,
                'Child is not owned by the verified launcher')
    value['stamps'] = stamps
    return value


def rows():
    with sqlite3.connect(f'file:{RUNTIME}/sessions.sqlite?mode=ro', uri=True) as db:
        require(db.execute('pragma quick_check').fetchone()[0] == 'ok', 'Session database is not healthy')
        return db.execute('select id,created_at,touched_at,session_version,body from fn_session').fetchall()


def active(rows_, env, now=None):
    now = time.time() if now is None else now
    return [row for row in rows_ if now-row[1] < int(env['IAM_SRA_SESSION_MAX_AGE'])
            and now-row[2] < int(env['IAM_SRA_SESSION_TTL'])
            and (json.loads(row[4]).get('pending') or json.loads(row[4])['state']['stage'] != 'ended')]


def request(url, env=None):
    headers = {'ngrok-skip-browser-warning': '1'}
    if env:
        headers['Authorization'] = 'Bearer ' + env['IAM_SRA_SYNTHETIC_ACCESS_TOKEN']
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def tunnel(backend_offline=False):
    # Inspect the existing process/config only. Authentication settings are never printed.
    candidates = []
    for path in Path('/proc').glob('[0-9]*/comm'):
        try:
            if path.read_text().strip() == 'ngrok':
                proc = path.parent
                if (proc / 'cwd').resolve() == ROOT.parent / '.tools/ngrok':
                    args = (proc / 'cmdline').read_text().split('\0')
                    require(any(ORIGIN.split('://')[1] in arg for arg in args), 'Tunnel domain differs')
                    candidates.append(int(proc.name))
        except (FileNotFoundError, PermissionError):
            continue
    require(len(candidates) == 1, 'Expected the existing authenticated ngrok tunnel; restore it manually before deployment')
    config = ROOT.parent / '.tools/ngrok/ngrok.yml'
    private(config)
    code, body, _ = request(ORIGIN + '/chat')
    offline = backend_offline and code == 502 and b'ERR_NGROK_8012' in body
    require(code in (200, 401, 403, 302) or offline, 'Existing HTTPS tunnel is unavailable')
    require(b'ERR_NGROK' not in body or offline, 'Ngrok returned an error page')
    return {'pid': candidates[0], 'arguments_sha256': hashlib.sha256((Path('/proc') / str(candidates[0]) / 'cmdline').read_bytes()).hexdigest(), 'config_sha256': hashlib.sha256(config.read_bytes()).hexdigest(), 'status': code}


def check_env(env):
    for name in ['OPENAI_API_KEY', 'IAM_OPENAI_MODEL', 'IAM_REMOTE_SCORING_SOURCE_SHA256',
                 'IAM_SHAREABLE_KNOWLEDGE_FILE', 'IAM_SHAREABLE_KNOWLEDGE_SHA256',
                 'IAM_LLM_MAX_REQUESTS', 'IAM_LLM_MAX_INTERVIEW_REQUESTS', 'IAM_LLM_DAILY_TOKEN_LIMIT',
                 'IAM_LLM_TEST_TOKEN_BUDGET', 'IAM_LLM_RPM', 'IAM_LLM_TPM', 'IAM_LLM_MAX_OUTPUT_TOKENS',
                 'IAM_HOSTED_TURN_MAX_OUTPUT', 'IAM_SRA_INFERENCE_WORKERS', 'IAM_SRA_MAX_SESSIONS',
                 'IAM_SRA_QUEUE_SIZE', 'IAM_SRA_SESSION_TTL', 'IAM_SRA_SESSION_MAX_AGE', 'IAM_SEMANTIC_VERIFY_MODE']:
        require(bool(env.get(name)), f'Missing authorised setting: {name}')
    require(env.get('IAM_LLM_PROVIDER') == 'openai', 'Hosted provider differs')
    require(env.get('IAM_SRA_COOKIE_SECURE') == '1', 'Secure cookies must remain enabled')
    require(ORIGIN in env.get('IAM_SRA_ALLOWED_ORIGINS', '').split(','), 'External origin is missing')
    for name in ['IAM_REMOTE_CITIZEN_SCORING_APPROVED', 'IAM_REMOTE_ORGANISATIONAL_SCORING_APPROVED',
                 'IAM_REMOTE_TECHNICAL_SCORING_APPROVED', 'IAM_REMOTE_EVIDENCE_REVIEW_APPROVED']:
        require(env.get(name) == '1', f'Authorised approval missing: {name}')
    keys = json.loads((RUNTIME / 'operator-secrets.json').read_text())
    require(all(env.get(key) == value for key, value in keys.items()), 'Operator credentials differ from live environment')
    for name, file in [('IAM_SRA_SESSION_DB', 'sessions.sqlite'), ('IAM_LLM_USAGE_JOURNAL', 'usage.sqlite')]:
        require(Path(env[name]).resolve() == RUNTIME / file, 'Runtime database path differs')
        private(RUNTIME / file)
        with sqlite3.connect(f'file:{RUNTIME/file}?mode=ro', uri=True) as db:
            require(db.execute('pragma quick_check').fetchone()[0] == 'ok', 'Runtime database is not healthy')
    return keys


def clean():
    require(not git('status', '--porcelain', '--untracked-files=no'), 'Tracked working tree changes exist; refusing deployment')


def stage(commit):
    folder = Path(tempfile.mkdtemp(prefix='stage-', dir=OPS))
    source = folder / 'source'
    source.mkdir()
    archive = folder / 'source.tar'
    run(['git', 'archive', '--format=tar', '-o', str(archive), commit])
    with tarfile.open(archive) as tar:
        tar.extractall(source, filter='data')
    (source / 'references/private').symlink_to((ROOT / 'references/private').resolve(), target_is_directory=True)
    # Reuse the installed, locked dependencies only when target manifests match.
    for file in ['app/package.json', 'app/package-lock.json']:
        require((source / file).read_bytes() == (ROOT / file).read_bytes(), 'Frontend dependencies differ; install/review target dependencies separately')
    require((ROOT / 'app/node_modules').is_dir(), 'Installed frontend dependencies missing')
    (source / 'app/node_modules').symlink_to((ROOT / 'app/node_modules').resolve(), target_is_directory=True)
    env = dict(os.environ, PATH=str(NODE) + ':' + os.environ.get('PATH', ''), VITE_PARTNER_REVIEW='1')
    run([str(NODE / 'npm'), 'run', 'build'], cwd=source / 'app', env=env, capture=False)
    assets = b''.join(p.read_bytes() for p in (source / 'app/dist/assets').glob('*.js'))
    require(b'Question feedback' in assets and (b'feedback-question-' in assets or b'question-feedback-' in assets),
            'Partner-review UI markers are absent from built assets')
    return source


def compatibility(source, env):
    # Copy, never replace, the runtime DB. Startup restoration is exercised in isolation.
    folder = Path(tempfile.mkdtemp(prefix='restore-', dir=OPS))
    try:
        copy = folder / 'sessions.sqlite'
        with sqlite3.connect(f'file:{RUNTIME}/sessions.sqlite?mode=ro', uri=True) as src, sqlite3.connect(copy) as dst:
            src.backup(dst)
        os.chmod(copy, 0o600)
        env = dict(env, PYTHONPATH=str(source / 'src'), IAM_SRA_SESSION_DB=str(copy), IAM_LLM_USAGE_JOURNAL=str(folder / 'usage.sqlite'))
        code = textwrap.dedent('''
    import json,os,socket
    from iam_sra import inference
    # All attempted inference/network traffic fails closed during deployment checks.
    def forbidden(*a,**k): raise RuntimeError('Deployment checks prohibit inference/network')
    inference.HostedProvider.generate=forbidden
    socket.socket.connect=forbidden
    from iam_sra.api import create_app
    app=create_app();m=app.extensions['iam_sra']
    m.adapter.readiness()
    print(json.dumps({'restored':len(m.records),'feedback':sum(len(getattr(r.engine,'question_feedback',{})) for r in m.records.values())}))
    m.close()
    ''')
        result = run([str(PYTHON), '-c', code], cwd=source, env=env)
        info = json.loads(result.splitlines()[-1])
        # Expired records may be removed in the isolated copy according to existing retention.
        live = [r for r in rows() if time.time()-r[1] < int(env['IAM_SRA_SESSION_MAX_AGE']) and time.time()-r[2] < int(env['IAM_SRA_SESSION_TTL'])]
        require(info['restored'] == len(live), 'Not all retained interviews restored')
        require(info['feedback'] == sum(len(json.loads(r[4])['state'].get('question_feedback', {})) for r in live), 'Feedback restoration differs')
        return info
    finally:
        shutil.rmtree(folder)


def runtime_compatibility(previous, target):
    """Allow only the reviewed interviewer-policy migration, never schema/runtime drift."""
    fixed = ['configs/gunicorn_api.py']
    for path in fixed:
        require(git('rev-parse', previous + ':' + path) == git('rev-parse', target + ':' + path),
                'Runtime/launcher compatibility changed; review migration separately')
    identity = ['configs/fn_interview.json', 'src/iam_sra/api/session_repository.py', 'src/iam_sra/fn_interview.py',
                'src/iam_sra/api/adapter.py', 'src/iam_sra/natural_turn.py',
                'scripts/start-observable-assistant.py']
    if all(git('rev-parse', previous + ':' + path) == git('rev-parse', target + ':' + path)
           for path in identity):
        return {'transition': 'none'}
    if previous == POLICY_TRANSITION_BASE:
        source, destination, direction = previous, target, 'forward'
    elif target == POLICY_TRANSITION_BASE:
        # Reverse code is syntactically permitted only for this exact transition;
        # compatibility() below must prove the live DB contains no 3.1-only sessions
        # before the release is stopped or replaced.
        source, destination, direction = target, previous, 'rollback'
    else:
        raise RuntimeError('Only the reviewed 3.0/3.1 interviewer-policy transition is permitted')
    natural_source=git('show', destination + ':src/iam_sra/natural_turn.py')
    match=re.search(r"^VERSION = '([^']+)'$",natural_source,re.M)
    policy_version=match.group(1) if match else None
    require(policy_version in POLICY_TRANSITION_PATCHES,
            'Only an explicitly reviewed FN natural-turn policy version is permitted')
    require(git('diff', '--name-only', source, destination, '--', *identity).splitlines()
            == sorted(identity), 'Unexpected files changed in the interviewer-policy migration')
    patch = git('diff', '--binary', source, destination, '--', *identity)
    require(hashlib.sha256(patch.encode()).hexdigest() == POLICY_TRANSITION_PATCHES[policy_version],
            'Interviewer-policy runtime patch differs from the reviewed transition')
    # Forward restore is exercised below on a private SQLite copy. Registered
    # FN configuration and DB schema/migrations must remain byte-identical.
    for path in ['src/iam_sra/api/migrations/001_fn_sessions.sql',
                 'src/iam_sra/api/migrations/002_minimal_interviewer.sql']:
        require(git('rev-parse', previous + ':' + path) == git('rev-parse', target + ':' + path),
                'Registered FN methodology or database schema changed')
    return {'transition': f'fn-natural-turn-3.0.0-to-{policy_version.removeprefix("fn-natural-turn-")}', 'direction':direction,
            'database_restore_required_before_switch':direction=='rollback'}


def result_clarification_environment(env, confirmed=False):
    """Opt in only for separately approved hosted processing, never shared-token mode."""
    result = dict(env)
    if not confirmed:
        return result
    require(result.get('IAM_LLM_PROVIDER') == 'openai',
            'Result clarification approval is limited to the configured OpenAI deployment')
    require(result.get('IAM_HOSTED_USAGE_MODE') != 'complimentary_synthetic',
            'Result clarification is not enabled in provider data-sharing mode')
    if result.get('IAM_HOSTED_USAGE_MODE') == 'approved_research':
        require(result.get('IAM_RESEARCH_PROCESSING_APPROVED') == '1'
                and result.get('IAM_PROVIDER_DATA_SHARING_DISABLED_CONFIRMED') == '1',
                'Institutional processing and disabled provider sharing must already be confirmed')
    result['IAM_REMOTE_RESULT_CLARIFICATION_APPROVED'] = '1'
    return result



def health(env, source):
    code, body, _ = request('http://127.0.0.1:18525/v1/health', env)
    require(code == 200 and json.loads(body).get('status') == 'ready', 'API readiness failed')
    code, body, _ = request('http://127.0.0.1:15525/chat')
    require(code == 200 and body == (source / 'app/dist/index.html').read_bytes(), 'Served frontend differs from staged build')
    for asset in (source / 'app/dist/assets').glob('*'):
        code, body, _ = request('http://127.0.0.1:15525/assets/' + asset.name)
        require(code == 200 and body == asset.read_bytes(), 'Served frontend asset differs from staged build')
    code, body, headers = request('http://127.0.0.1:18525/v1/capabilities', env)
    require(code == 200 and json.loads(body)['readiness']['ready'], 'Existing interview access code no longer accepted')
    require('Secure' in headers.get('Set-Cookie', ''), 'Secure cookie missing')
    code, body, _ = request(ORIGIN + '/chat')
    if code == 200:
        require(body == (source / 'app/dist/index.html').read_bytes(), 'External partner frontend differs from staged build')
    else:
        require(code in (401, 403, 302), 'External partner link is unavailable')
    # Unauthenticated diagnostics remain protected.
    for path in ['/v1/dev/status', '/v1/research/sessions/not-a-session/export']:
        require(request('http://127.0.0.1:18525' + path)[0] in (401, 403, 404), 'Private endpoint was exposed')


def stop(processes):
    current = owned()
    require(current == processes, 'Owned process identity changed during preflight')
    os.kill(current['launcher_pid'], signal.SIGINT)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if all(not Path(f'/proc/{pid}').exists() for pid in [current['launcher_pid'], *current['children']]):
            return
        time.sleep(.25)
    raise RuntimeError('Graceful launcher shutdown did not finish; no unrelated process was killed')


def wait_ports():
    # The unchanged launcher probes bind() without SO_REUSEADDR. Let TIME_WAIT
    # expire before handing it the ports; never kill a process to free a port.
    for _ in range(90):
        try:
            with socket.socket() as api, socket.socket() as ui:
                api.bind(('127.0.0.1',18525)); ui.bind(('127.0.0.1',15525))
            return
        except OSError:
            time.sleep(1)
    raise RuntimeError('Application ports did not become available; no process was killed')


def start(env):
    wait_ports()
    require(run(['tmux', 'display-message', '-p', '-t', 'iam-sraa-partners', '#{pane_current_command}']) in ('bash', 'sh'), 'Application tmux pane is not an idle shell')
    # The runner reads a private JSON file; credentials never appear on argv or tmux command line.
    command = 'cd ' + str(ROOT) + ' && ' + str(PYTHON) + ' ' + str(OPS / 'launch.py')
    run(['tmux', 'send-keys', '-t', 'iam-sraa-partners', '-l', command])
    run(['tmux', 'send-keys', '-t', 'iam-sraa-partners', 'Enter'])
    for _ in range(90):
        try:
            proc = owned()
            if read_env(proc['children'][0]).get('IAM_SRA_ALLOWED_ORIGINS') == env['IAM_SRA_ALLOWED_ORIGINS']:
                if request('http://127.0.0.1:18525/v1/health', env)[0] == 200:
                    return
        except (OSError, RuntimeError, ValueError, urllib.error.URLError):
            pass
        time.sleep(1)
    raise RuntimeError('Restart did not become healthy within 90 seconds')


def install(source):
    temporary = ROOT / 'app/dist.deploy-new'
    require(not temporary.exists(), 'Unfinished asset install requires operator review')
    shutil.copytree(source / 'app/dist', temporary)
    old = ROOT / 'app/dist'
    if old.exists():
        old.rename(OPS / ('dist-' + str(time.time_ns())))
    temporary.rename(old)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check', metavar='TESTED_TARGET')
    modes.add_argument('--deploy', metavar='TESTED_TARGET')
    modes.add_argument('--rollback', action='store_true')
    modes.add_argument('--recover', action='store_true', help='Finish an interrupted, already-staged deployment when its owned launcher has exited')
    parser.add_argument('--approve-result-clarification', action='store_true',
                        help='Explicitly approve hosted clarification using the already-approved profile rubric; requires --approve to deploy')
    parser.add_argument('--approve', action='store_true', help='Explicit approval to stop/restart the confirmed application')
    parser.add_argument('--rotate-access-code', action='store_true', help='Explicitly issue a new partner interview credential; never changes provider/developer keys')
    parser.add_argument('--allow-active', action='store_true', help='Separately approve interrupting retained unfinished interviews')
    args = parser.parse_args()
    require(not (args.approve_result_clarification and (args.rollback or args.recover)),
            'Result-clarification approval applies only to a checked/deployed forward release')
    require(socket.gethostname() == 'liono' and ROOT == Path.home() / 'IAM_CC/iam-sraa-minimal-interviewer', 'This deployment is configured only for liono and its established checkout')
    private(RUNTIME); private(RUNTIME / 'operator-secrets.json')
    OPS.mkdir(mode=0o700, exist_ok=True); private(OPS)
    with open(OPS / 'deploy.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        clean()
        require(PYTHON.is_file() and (NODE / 'node').is_file(), 'Established Python/Node executable missing')
        require(args.check or args.approve, 'Use --approve after reviewing --check to authorise deployment')
        if args.recover:
            require(not args.rotate_access_code, 'Recovery reuses its already prepared code and credential')
            manifest=json.loads((OPS / 'pending-deployment.json').read_text())
            require(git('rev-parse','HEAD') == manifest['target'], 'Interrupted checkout is not the staged target')
            try:
                owned()
            except FileNotFoundError:
                pass
            else:
                raise RuntimeError('A verified application is running; use a normal deployment')
            private(OPS / 'environment.json')
            env=json.loads((OPS / 'environment.json').read_text()); check_env(env)
            source=Path(manifest['stage'])
            require(source.is_relative_to(OPS) and source.is_dir(), 'Staged recovery assets are missing')
            compatibility(source,env)
            before=tunnel(backend_offline=True)
            start(env); health(env,source)
            after=tunnel()
            require({k:v for k,v in after.items() if k!='status'} == {k:v for k,v in before.items() if k!='status'}, 'Tunnel changed during recovery')
            compatibility(ROOT,env)
            write(OPS / 'last-deployment.json',manifest)
            print('RECOVERED DEPLOYMENT '+manifest['target']+'; API and exact frontend assets verified; '+ORIGIN+'/chat')
            return
        processes = owned()
        env = read_env(processes['children'][0])
        keys = check_env(env)
        previous_env, previous_keys = dict(env), dict(keys)
        # This flag changes only the staged deployment environment. The
        # previous environment is retained verbatim for rollback.
        env = result_clarification_environment(env, args.approve_result_clarification)
        previous = git('rev-parse', 'HEAD')
        target = json.loads((OPS / 'last-deployment.json').read_text())['previous'] if args.rollback else git('rev-parse', '--verify', (args.check or args.deploy) + '^{commit}')
        if not args.rollback:
            require(git('branch', '--show-current') in (BRANCH, ''), 'Unexpected deployment branch')
            run(['git', 'merge-base', '--is-ancestor', previous, target])
        # Runtime/protocol changes require a separate migration review, including rollback compatibility.
        runtime_compatibility(previous, target)
        require(request('http://127.0.0.1:18525/v1/health', env)[0] == 200, 'Existing API is not healthy; operator recovery required')
        before_tunnel = tunnel()
        source = stage(target)
        run([str(PYTHON), '-c', 'import gunicorn,openai,flask,pydantic,presidio_analyzer,spacy'], env=env, capture=False)
        preflight_env = dict(env, PYTHONPATH=str(source / 'src'))
        run([str(PYTHON), 'scripts/check-privacy.py', '--output', str(source.parent / 'privacy.json')], cwd=source, env=preflight_env, capture=False)
        restored = compatibility(source, env)
        # The previous code also must restore the current runtime for automatic rollback.
        compatibility(ROOT, env)
        count = len(active(rows(), env))
        print(json.dumps({'target':target, 'previous':previous, 'active_interviews':count, 'restoration':restored,
                          'privacy':'passed', 'frontend':'partner-review build verified', 'tunnel_status':before_tunnel['status']}), flush=True)
        if args.check:
            print('CHECK PASSED; service unchanged.' + (' Deployment blocked while interviews are active.' if count else ''))
            return
        require(args.approve, 'Use --approve after reviewing --check to authorise deployment')
        require(not count or args.allow_active, 'Active interviews exist; no service was stopped')
        # Preserve the exact observed environment, including authorised settings and operator keys.
        if args.rotate_access_code:
            require(not args.rollback, 'Choose rollback or access-code rotation, not both')
            keys = dict(keys, IAM_SRA_SYNTHETIC_ACCESS_TOKEN=secrets.token_urlsafe(30))
            env = dict(env, IAM_SRA_SYNTHETIC_ACCESS_TOKEN=keys['IAM_SRA_SYNTHETIC_ACCESS_TOKEN'])
        if args.rollback:
            last = json.loads((OPS / 'last-deployment.json').read_text())
            private(Path(last['previous_environment'])); private(Path(last['previous_credentials']))
            env = json.loads(Path(last['previous_environment']).read_text())
            keys = json.loads(Path(last['previous_credentials']).read_text())
        release = Path(tempfile.mkdtemp(prefix='release-', dir=OPS))
        write(release / 'environment-before.json', previous_env)
        write(release / 'credentials-before.json', previous_keys)
        write(OPS / 'environment.json', env)
        runner = "import json,os\nfrom pathlib import Path\nenv=json.loads(Path(" + repr(str(OPS / 'environment.json')) + ").read_text())\nos.chdir(" + repr(str(ROOT)) + ")\nos.execve(" + repr(str(PYTHON)) + "," + repr([str(PYTHON), *LAUNCH]) + ",env)\n"
        fd=os.open(OPS / 'launch.py', os.O_CREAT|os.O_WRONLY|os.O_TRUNC|os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd,'w') as stream: stream.write(runner)
        if Path(__file__).resolve() != (OPS / 'deploy-tool.py').resolve():
            shutil.copyfile(__file__, OPS / 'deploy-tool.py')
        os.chmod(OPS / 'deploy-tool.py', 0o600)
        # Keep a complete rollback release even if deployment target changes this helper later.
        rollback_source = stage(previous)
        manifest = {'previous': previous, 'target':target, 'previous_stage':str(rollback_source), 'stage':str(source), 'time':time.time(), 'previous_environment':str(release / 'environment-before.json'), 'previous_credentials':str(release / 'credentials-before.json')}
        write(OPS / 'pending-deployment.json', manifest)
        clean()
        require(not active(rows(), env) or args.allow_active, 'An interview became active during staging; no service was stopped')
        require(tunnel() == before_tunnel, 'Tunnel changed during preflight')
        require(not active(rows(), previous_env) or args.allow_active, 'An interview became active; no service was stopped')
        activate(target, previous, source, rollback_source, env, before_tunnel, processes, manifest, args.rollback, previous_env, previous_keys, keys)


def apply_configuration(env, keys):
    write(OPS / 'environment.json', env)
    write(RUNTIME / 'operator-secrets.json', keys)


def activate(target, previous, source, rollback_source, env, before_tunnel, processes, manifest, rollback=False, previous_env=None, previous_keys=None, keys=None):
    stopped = False
    try:
        stopped = True; stop(processes)
        # Recheck persisted committed state after graceful shutdown, before changing code.
        compatibility(source, env)
        if keys is not None:
            apply_configuration(env, keys)
        if rollback:
            git('switch', '--detach', target)
        else:
            git('merge', '--ff-only', target)
        install(source)
        start(env)
        health(env, source)
        require(tunnel() == before_tunnel, 'Tunnel configuration/access response changed')
        compatibility(ROOT, env)
        write(OPS / 'last-deployment.json', manifest)
        print(f'DEPLOYED {target}; API ready; exact frontend assets verified; retained sessions restore; partner link {ORIGIN}/chat')
    except BaseException:
        if stopped:
            try:
                recovery_env = previous_env if previous_env is not None else env
                # Never stop the candidate until the previous code has proved
                # it can restore the current database. A policy downgrade may
                # be intentionally unsupported after new interviews exist.
                compatibility(rollback_source, recovery_env)
                try:
                    current = owned(); stop(current)
                except FileNotFoundError:
                    pass
                clean()
                git('switch', '--detach', previous)
                install(rollback_source)
                if previous_keys is not None:
                    apply_configuration(recovery_env, previous_keys)
                start(recovery_env); health(recovery_env, rollback_source)
                print('Previous working code/assets restored; runtime databases and credentials were not replaced.', file=sys.stderr)
            except BaseException:
                print('AUTOMATIC ROLLBACK BLOCKED: inspect private runtime logs; databases were not replaced.', file=sys.stderr)
        raise



if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        # CalledProcessError can contain credential-bearing environment/transport text: never print it.
        print('Deployment blocked: ' + (str(error) if isinstance(error, RuntimeError) else type(error).__name__) + '. No credentials logged.', file=sys.stderr)
        sys.exit(1)
