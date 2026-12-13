#!/usr/bin/env python3
"""Real Firefox against temporary actual API/UI; fake hosted transport, real privacy."""
import argparse,json,os,secrets,socket,subprocess,sys,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from werkzeug.serving import make_server
ROOT=Path(__file__).resolve().parents[1]
os.chdir(ROOT)
os.umask(0o077)
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--profiles',action='store_true',help='Actual mock onboarding for all profiles, with a test-only exception and retry.')
args=parser.parse_args()
with TemporaryDirectory(prefix='iam-observable-browser-') as runtime:
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    access,dev=secrets.token_urlsafe(40),secrets.token_urlsafe(40)
    os.environ.update(IAM_LLM_PROVIDER='mock',IAM_CHAT_SYNTHETIC_REHEARSAL='1',IAM_CHAT_ENV='development',
        IAM_CHAT_DEV_TRACE_ENABLED='1',IAM_CHAT_DEV_TRACE_DETAIL='full_synthetic',IAM_CHAT_DEV_TRACE_TOKEN=dev,
        IAM_SRA_SYNTHETIC_ACCESS_TOKEN=access,IAM_SRA_API_SECRET=secrets.token_urlsafe(40),
        IAM_SRA_SESSION_DB=str(Path(runtime)/'sessions.sqlite'),IAM_SRA_UI_PORT=str(port),
        IAM_SEMANTIC_VERIFY_MODE='off',HOST='127.0.0.1')
    from iam_sra import inference
    from iam_sra.mock_interviewer import demo_response
    failed=False
    def profile_fixture(system,payload,schema):
        global failed
        if json.loads(payload).get('answer')=='We operate aircraft and manage deliveries.' and not failed:
            failed=True
            raise TypeError('PRIVATE_BROWSER_SENTINEL must never be exposed')
        return demo_response(system,payload,schema)
    fake=inference.MockProvider(profile_fixture if args.profiles else demo_response)
    if not args.profiles:
        fake.name='openai';fake.model='scripted-browser-only';fake.usage_mode='synthetic_private'
    inference.make_provider=lambda:fake
    from iam_sra.api import create_app
    app=create_app({'TESTING':True})
    server=make_server('127.0.0.1',0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start()
    env={**os.environ,'IAM_SRA_API_TARGET':f'http://127.0.0.1:{server.server_port}',
        'BASE':f'http://127.0.0.1:{port}','IAM_TEST_DEV_TOKEN':dev,'IAM_TEST_ACCESS_TOKEN':access,
        'IAM_TEST_OUTPUT':str(ROOT/('.runtime/mock-onboarding-retest/browser' if args.profiles else '.runtime/browser-observable'))}
    child=subprocess.Popen([sys.executable,'serve_app.py'],cwd=ROOT/'app',env=env)
    try:
        time.sleep(1)
        driver='tests/mock_profiles_debug.mjs' if args.profiles else 'tests/observable_debug.mjs'
        result=subprocess.run([str(ROOT.parent/'.tools/node-v22.23.5/bin/node'),driver],cwd=ROOT/'app',env=env,timeout=300)
        raise SystemExit(result.returncode)
    finally:
        child.terminate()
        try:child.wait(5)
        except subprocess.TimeoutExpired:child.kill();child.wait()
        server.shutdown();server.server_close();app.extensions['iam_sra'].close()
