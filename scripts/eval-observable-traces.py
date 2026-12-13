#!/usr/bin/env python3
"""Offline event-accounting checks; never treats event validity as semantic quality."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from iam_sra.execution_trace import replay
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('trace')
a=p.parse_args()
trace=json.loads(Path(a.trace).read_text())
rows=[]
for turn in trace['turns']:
    events=turn['events']
    expected={}
    for event in events:
        for k,v in event.get('counters',{}).items():expected[k]=expected.get(k,0)+v
    rows.append({'turn_id':turn['turn_id'], 'counters_consistent':expected==turn['counters'],
        'monotonic':all(x['offset_seconds']<=y['offset_seconds'] for x,y in zip(events,events[1:])),
        'model_calls':sum(e['stage']=='provider.request' for e in events),
        'recorded_wall_seconds':turn['wall_seconds'], 'replay':replay(turn),
        'human_review':'required_for_interpretation_grounding_naturalness_and_score'})
print(json.dumps({'synthetic':trace.get('synthetic'), 'turns':rows,
    'limit':'Offline counters/reference checks only; no API, no new model judgments.'},indent=2))
if not all(r['counters_consistent'] and r['monotonic'] for r in rows):raise SystemExit(1)
