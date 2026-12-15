#!/usr/bin/env python3
"""Validate privately reviewed local-language passages; never upload or translate."""
import argparse
import json
from pathlib import Path
import sys
import os
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from hashlib import sha256
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('catalogue',type=Path)
p.add_argument('--candidate-environment',type=Path,help='Owner-only configuration for the authorised private synthetic screening scope')
p.add_argument('--original',type=Path,help='Verify all matching source hashes against this supplied original file')
a=p.parse_args()
if a.candidate_environment:
    path=a.candidate_environment
    if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_uid!=os.getuid():raise SystemExit('Candidate configuration must be owner-only')
    os.environ.update(json.loads(path.read_text()))
from iam_sra.knowledge_tool import validate_local_collection
data=validate_local_collection(json.loads(a.catalogue.read_text()),strict_metadata=True)
if a.original:
    digest=sha256(a.original.read_bytes()).hexdigest()
    if any(row['source']['sha256']!=digest for row in data['passages']):raise SystemExit('Original-file SHA-256 differs; review before ingestion.')
print(json.dumps({'status':'validated_not_uploaded','passages':len(data['passages']),'languages':sorted({r['language'] for r in data['passages']}),'catalogue_sha256':sha256(a.catalogue.read_bytes()).hexdigest()}))
