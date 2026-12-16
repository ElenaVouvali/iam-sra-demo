#!/usr/bin/env python3
"""Copy-only restoration/readiness check; blocks inference/network and preserves journals."""
import json,os,sqlite3,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
runtime=ROOT/'.runtime/partner-candidate';config=runtime/'refined-environment.json'
if config.is_symlink() or config.stat().st_mode & 0o077:raise SystemExit('Owner-only candidate configuration required')
env=json.loads(config.read_text())
subprocess.run([sys.executable,'scripts/run-private-spontaneous-candidate.py','--check'],cwd=ROOT,check=True)
with tempfile.TemporaryDirectory(prefix='usability-preflight-',dir=runtime) as folder:
    for original,name in [(runtime/'sessions.sqlite','sessions.sqlite'),(Path(env['IAM_LLM_USAGE_JOURNAL']),'usage.sqlite')]:
        with sqlite3.connect(f'file:{original}?mode=ro',uri=True) as a,sqlite3.connect(str(Path(folder)/name)) as b:a.backup(b)
        os.chmod(Path(folder)/name,0o600)
    copied=dict(env,PYTHONPATH=str(ROOT/'src'),IAM_SRA_SESSION_DB=str(Path(folder)/'sessions.sqlite'),IAM_LLM_USAGE_JOURNAL=str(Path(folder)/'usage.sqlite'))
    program='''import json,socket
from iam_sra.inference import HostedProvider
def forbidden(*a,**k):raise RuntimeError('No preflight inference/network')
HostedProvider.generate=forbidden
socket.socket.connect=forbidden
from iam_sra.api import create_app
from iam_sra.privacy import VERSION,CANDIDATE_VERSION
from iam_sra.knowledge_tool import search_tool
app=create_app();m=app.extensions['iam_sra'];m.adapter.readiness()
assert VERSION==CANDIDATE_VERSION
lookup=search_tool(m.adapter._collection,{'query':'What is PUMPS?','city':'Milan'},remote=True,shared=False)
assert any(r['id']=='public-it-pums-terminology' for r in lookup['passages'])
usage=m.adapter.provider.budget.snapshot()
print(json.dumps({'status':'passed','restored_retained_sessions':len(m.records),'privacy_policy':VERSION,
    'terminology':'verified','financial_allocation':usage.get('financial_allocation'),
    'hosted_calls':0}))
m.close()
'''
    result=subprocess.run([sys.executable,'-c',program],cwd=ROOT,env=copied,text=True,capture_output=True)
    if result.returncode:
        error=runtime/'usability-preflight-error.log'
        fd=os.open(error,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'w') as stream:stream.write(result.stderr)
        raise SystemExit('Copy-only candidate preflight failed. Inspect the owner-only candidate error log.')
    print(result.stdout.strip())
subprocess.run([sys.executable,'scripts/check-private-synthetic-privacy.py','--environment',str(config)],cwd=ROOT,check=True)
