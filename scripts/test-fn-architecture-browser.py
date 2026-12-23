#!/usr/bin/env python3
"""Exercise the built app and a temporary loopback-only synthetic API."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
from urllib.request import urlopen

from werkzeug.serving import make_server

@contextmanager
def process(args, **options):
    child = subprocess.Popen(args, **options)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--node', default='node', type=str)
args = parser.parse_args()
node = str(Path(args.node).resolve()) if '/' in args.node else args.node
root = Path(__file__).resolve().parents[1]
os.chdir(root)

with TemporaryDirectory(prefix='iam-sraa-browser-') as runtime:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        ui_port = sock.getsockname()[1]
    os.environ.update(IAM_LLM_PROVIDER='mock', IAM_CHAT_SYNTHETIC_REHEARSAL='1',
                      IAM_SRA_SESSION_DB=str(Path(runtime)/'interviews.sqlite'),
                      IAM_SRA_API_SECRET='local-browser-test-signing-secret-not-for-deployment',
                      IAM_SRA_UI_PORT=str(ui_port), HOST='127.0.0.1',
                      TLDEXTRACT_CACHE=str(Path(runtime)/'privacy-cache'))
    from iam_sra.api import create_app
    app = create_app()
    server = make_server('127.0.0.1', 0, app, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urlopen(f'http://127.0.0.1:{server.server_port}/v1/health', timeout=20) as response:
            print('Synthetic mock API health:', response.status, flush=True)
        env = dict(os.environ, IAM_SRA_API_TARGET=f'http://127.0.0.1:{server.server_port}')
        with process([os.sys.executable, 'serve_app.py'], cwd='app', env=env):
            base = f'http://127.0.0.1:{ui_port}'
            for _ in range(40):
                try:
                    urlopen(base, timeout=1).close()
                    break
                except OSError:
                    time.sleep(.1)
            # Keep the existing default for this script, while allowing focused
            # suites (such as the Configurable SRAA route checks) to select the
            # browser module that matches the bundle under test.
            browser_env = dict(env, BASE=base, ONLY=os.getenv('BROWSER_ONLY', 'fn-architecture-v2'),
                               WIDTHS=os.getenv('WIDTHS', '360,390,768,1440'))
            result = subprocess.run([node, 'tests/browser_check.mjs'],
                                    cwd='app', env=browser_env, timeout=110)
            if result.returncode == 0:
                manager = app.extensions['iam_sra']
                from iam_sra.privacy import PrivacyError
                for sid, row in manager.records.items():
                    try:
                        record = manager.research_export(sid)
                    except PrivacyError as exc:
                        print('Research export screening fields:',
                              sorted({finding.get('field_path', 'root') for finding in exc.findings}))
                        raise SystemExit(1) from None
                    assert row.engine.stage == 'ended'
                    assert len(record['indicator_assessments']) == 15
                print('Screened synthetic research record check passed.', flush=True)
            raise SystemExit(result.returncode)
    finally:
        server.shutdown()
        server.server_close()
        app.extensions['iam_sra'].close()
