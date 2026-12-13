#!/usr/bin/env python3
"""Deterministic lexical benchmark on reviewed fictional qrels; no model/network."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from iam_sra.knowledge_tool import search_tool
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',default='.runtime/retrieval-evaluation.json')
a=parser.parse_args();root=Path(__file__).resolve().parents[1]
collection=root/'eval/observable-assistant/knowledge.json'
os.environ['IAM_SHAREABLE_KNOWLEDGE_FILE']=str(collection)
os.environ['IAM_SHAREABLE_KNOWLEDGE_SHA256']=sha256(collection.read_bytes()).hexdigest()
results=[];start=time.monotonic()
for case in map(json.loads,(root/'eval/observable-assistant/retrieval-cases.jsonl').read_text().splitlines()):
 then=time.monotonic()
 from iam_sra.privacy import PrivacyError
 try:r=search_tool(None,{k:case[k] for k in ('query','city','scope')},remote=True,shared=True)
 except PrivacyError:r={'status':'privacy_rejected_query_or_catalogue','passages':[]}
 ids=[p['id'] for p in r['passages']];gold=case['supporting_ids']
 rr=next((1/(n+1) for n,i in enumerate(ids) if i in gold),0)
 predicted=(r['status']=='retrieved' or r['status']=='only_general_background' and case['scope']!='local')
 results.append({'id':case['id'],'split':case['split'],'status':r['status'],'ids':ids,'hit':bool(rr),'reciprocal_rank':rr,
                 'answerable':case['answerable'],'predicted_answerable':predicted,'seconds':time.monotonic()-then})
answerable=[r for r in results if r['answerable']];abstained=[r for r in results if not r['predicted_answerable']];unanswerable=[r for r in results if not r['answerable']]
value={'synthetic':True,'strategy':'lexical_bm25','cases':len(results),'recall_at_3':sum(r['hit'] for r in answerable)/len(answerable),
 'mrr':sum(r['reciprocal_rank'] for r in answerable)/len(answerable),
 'abstention_precision':sum(not r['answerable'] for r in abstained)/max(1,len(abstained)),
 'abstention_recall':sum(not r['predicted_answerable'] for r in unanswerable)/len(unanswerable),
 'wall_seconds':time.monotonic()-start,'results':results,'corpus_sha256':sha256(collection.read_bytes()).hexdigest(),
 'limitations':['Fictional manually authored qrels require human review.','Retrieval cannot establish semantic entailment or current operations.','No dense index or hosted model tested.']}
path=Path(a.output);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
fd=os.open(path,os.O_CREAT|os.O_TRUNC|os.O_WRONLY|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,'w') as stream:json.dump(value,stream,indent=2)
print(json.dumps({k:v for k,v in value.items() if k!='results'},indent=2))
