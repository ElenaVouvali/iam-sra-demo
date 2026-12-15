#!/usr/bin/env python3
"""Serve the built private UI on a temporary port; browser API is fully mocked."""
import os,socket,subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
with socket.socket() as sock:
    sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
env=dict(os.environ,HOST='127.0.0.1',IAM_SRA_UI_PORT=str(port),BASE=f'http://127.0.0.1:{port}')
p=subprocess.Popen([sys.executable,'serve_app.py'],cwd=root/'app',env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
    time.sleep(1)
    subprocess.run([str(root.parent/'.tools/node-v22.23.5/bin/node'),'tests/candidate_usability_browser.mjs'],cwd=root/'app',env=env,check=True,timeout=100)
finally:
    p.terminate();p.wait(10)
