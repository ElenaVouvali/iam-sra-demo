#!/usr/bin/env python3
"""Authenticated private trace export and offline replay. Tokens never go in URLs."""
import argparse,json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--input');p.add_argument('--turn',type=int)
p.add_argument('--base',default='http://127.0.0.1:18510');p.add_argument('--session');p.add_argument('--output')
a=p.parse_args()
if a.input:
 from iam_sra.execution_trace import replay
 value=json.loads(Path(a.input).read_text());turn=next(t for t in value['turns'] if t['turn_id']==a.turn)
 print(json.dumps(replay(turn),indent=2));sys.exit()
from urllib.parse import urlparse
url=urlparse(a.base)
if url.scheme!='http' or url.hostname not in {'localhost','127.0.0.1'}:p.error('Use a verified loopback endpoint or SSH forward.')
import httpx
# Explicit operator-provided owner cookie + separate developer credential.
with httpx.Client(base_url=a.base,trust_env=False,cookies={'iam_sra_owner':os.environ['IAM_DEBUG_OWNER_COOKIE']}) as client:
 data=client.get(f'/v1/dev/sessions/{a.session}/trace',headers={'Authorization':'Bearer '+os.environ['IAM_CHAT_DEV_TRACE_TOKEN']}).raise_for_status().json()['trace']
 if not a.output:p.error('--output is required for private trace export.')
 path=Path(a.output);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 fd=os.open(path,os.O_CREAT|os.O_WRONLY|os.O_TRUNC|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'w') as stream:json.dump(data,stream,ensure_ascii=False,indent=2)
 print('Private trace exported. No model request was made.')
