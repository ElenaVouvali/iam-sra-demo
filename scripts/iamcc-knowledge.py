#!/usr/bin/env python3
"""Local inventory/build/review CLI. No network, provider upload or automatic permission."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))


def private_write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd=os.open(path,os.O_CREAT|os.O_TRUNC|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as stream:json.dump(data,stream,ensure_ascii=False,indent=2)


def inventory(root):
    registers=[]
    for path in (root/'references').glob('*register*.json'):
        registers.append((path.name,json.loads(path.read_text())))
    known={}
    def walk(node,origin):
        if isinstance(node,dict):
            if isinstance(node.get('sha256'),str):known.setdefault(node['sha256'],[]).append({
                k:node[k] for k in ('document','version','status','source_status','permitted_use','date') if k in node} | {'register':origin})
            for value in node.values():walk(value,origin)
        elif isinstance(node,list):
            for value in node:walk(value,origin)
    for name,value in registers:walk(value,name)
    rows=[]
    for path in sorted((root/'references/private').rglob('*')):
        if path.is_file() and path.suffix.casefold() in {'.pdf','.xlsx','.docx','.json','.pptx'}:
            digest=sha256(path.read_bytes()).hexdigest()
            rows.append({'path':str(path.resolve()),'filename':path.name,'sha256':digest,
                'bytes':path.stat().st_size,'registration':known.get(digest,[]),
                'hash_status':'registered_exact' if digest in known else 'not_registered',
                'document_control_version':'unknown_unless_registered','category':'methodology' if 'SRAA ' in path.name or 'scales_v4' in path.name else 'requires_operator_review',
                'local_access':True,'codex_content_permission':False,'remote_processing_allowed':False,'data_sharing_allowed':False})
    present={r['sha256'] for r in rows}
    return {'format_version':1,'scope':'metadata_and_hash_only','sources':rows,
            'missing_registered_hashes':sorted(set(known)-present),'duplicate_hashes':[
                h for h in present if sum(r['sha256']==h for r in rows)>1]}


def chunks(text,maximum=250):
    # Paragraph/row boundaries are preserved; never coalesce different PDF pages.
    current=[];count=0
    for paragraph in re.split(r'\n\s*\n',text):
        words=paragraph.split()
        if not words:continue
        if current and count+len(words)>maximum:
            yield '\n\n'.join(current);current=[];count=0
        if len(words)>maximum:
            for start in range(0,len(words),maximum):
                yield ' '.join(words[start:start+maximum])
        else:current.append(paragraph.strip());count+=len(words)
    if current:yield '\n\n'.join(current)


def build(manifest):
    passages=[]
    for source in manifest['sources']:
        if source['category']=='methodology':raise ValueError('Keep scoring/methodology references outside conversational RAG.')
        path=Path(source['path']);raw=path.read_bytes()
        if sha256(raw).hexdigest()!=source['sha256']:raise ValueError('Original source hash differs.')
        text=(subprocess.check_output(['pdftotext','-layout',str(path),'-'],text=True) if path.suffix.casefold()=='.pdf' else raw.decode())
        for page,body in enumerate(text.split('\f'),1):
            for number,chunk in enumerate(chunks(body),1):
                passages.append({'id':f"{source['source_id']}-p{page}-{number}",'text':chunk,
                    'search_text':source.get('heading','')+' '+chunk,'city':source.get('city'),
                    'topic':source.get('topic'),'profiles':source.get('profiles',[]),
                    'source':{'document':path.name,'sha256':source['sha256'],'locator':f'page {page}, paragraph group {number}',
                              'version':source['version'],'date':source.get('date'),'source_status':'unreviewed_extraction'},
                    'permitted_use':['researcher_reference'],'remote_processing_allowed':False,'data_sharing_allowed':False})
    return {'schema_version':'iam-shareable-knowledge-1','passages':passages,
            'review_notice':'Review every excerpt, locator, extraction and permission. Nothing is approved automatically.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['inventory','build','validate'])
    parser.add_argument('--root',default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument('--manifest');parser.add_argument('--output',required=True)
    parser.add_argument('--approve-local-extraction',action='store_true')
    args=parser.parse_args()
    if args.action=='inventory':value=inventory(Path(args.root))
    elif args.action=='build':
        if not args.approve_local_extraction:parser.error('Explicit local extraction approval is required.')
        value=build(json.loads(Path(args.manifest).read_text()))
    else:
        from iam_sra.knowledge_tool import load_shareable_collection
        value=load_shareable_collection()
        if value is None:parser.error('Configure the catalogue and its exact hash.')
        value={'valid':True,'passages':len(value['passages'])}
    private_write(args.output,value)
    print(json.dumps({'output':args.output,'sha256':sha256(Path(args.output).read_bytes()).hexdigest()}))
if __name__=='__main__':main()
