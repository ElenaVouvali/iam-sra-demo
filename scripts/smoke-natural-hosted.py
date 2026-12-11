#!/usr/bin/env python3
"""Explicit, one-turn synthetic hosted smoke. May incur provider charges."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--execute-authorised-synthetic-call', action='store_true', required=True)
args = parser.parse_args()
from iam_sra.inference import make_provider
from iam_sra.chat_client import ChatClient

provider = make_provider()
if provider is None or provider.name == 'mock' or provider.usage_mode == 'approved_research':
    raise SystemExit('Configure a hosted synthetic usage mode explicitly.')
# This read-only API check establishes model access, never programme eligibility.
if provider.name == 'openai':
    provider.sdk.with_options(timeout=15, max_retries=0).models.retrieve(provider.model)
client = ChatClient(provider=provider)
client.bind_session('fictional-smoke', 0)
client.external_deadline = time.monotonic()+60
request = {
    'profile': 'citizen', 'depth': 'short', 'context': {'city':'Coimbra'},
    'answer': 'Would drones necessarily use less energy than electric vans?',
    'current_answer_id':'m1', 'original_context': [], 'recent_dialogue': [],
    'fn': {
        'allowed_objectives': {'open_priorities':'topics'},
        'evidence_goal':'open_priorities', 'purpose':'Hear the participant concerns.',
        'eligible_next_objectives':[], 'eligible_current_follow_up':None,
        'unconsidered_stages':['topics']
    }
}
turn = client.natural_turn(request)
print(json.dumps({'synthetic':True, 'model':provider.model, 'turn':turn,
                  'metrics':client.last_metrics, 'usage':provider.budget.snapshot()}, indent=2))
