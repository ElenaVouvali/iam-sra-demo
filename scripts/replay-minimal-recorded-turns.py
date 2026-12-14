#!/usr/bin/env python3
"""Offline replay of the recorded hosted organisational validator failures."""
import argparse
import json
import sqlite3

from iam_sra.chat_client import ChatClient
from iam_sra.chat_session import ChatSession
from iam_sra.inference import MockProvider
from iam_sra.natural_turn import validate_turn
from iam_sra.readiness_bank import load_bank


def load_failures(path):
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        rows = db.execute('select body from fn_session').fetchall()
    finally:
        db.close()
    for (body,) in rows:
        saved = json.loads(body)
        state = saved.get('state', {})
        if state.get('profile') != 'organisational':
            continue
        messages = state.get('messages', [])
        for trace in state.get('execution_turns', []):
            if trace.get('outcome') != 'failed':
                continue
            response = next((event for event in trace.get('events', [])
                             if event.get('stage') == 'provider.response'
                             and event.get('content_status') == 'screened'), None)
            validation = next((event for event in trace.get('events', [])
                               if event.get('stage') == 'validate'
                               and event.get('outcome') == 'failed'), None)
            if not response or not validation:
                continue
            user = next((message for message in messages
                         if message.get('role') == 'respondent'
                         and message.get('revision') == trace.get('revision')
                         and message.get('act') == 'answer'), None)
            if not user:
                continue
            raw = json.loads(response['data']['text'])
            action = {'clarify': 'clarify', 'rephrase': 'clarify',
                      'conclude': 'finish'}.get(raw.get('action'), 'continue')
            minimal = {'reply': raw['reply'], 'action': action, 'focus': None}
            yield {'failure': validation.get('reason'), 'revision': trace['revision'],
                   'profile': state['profile'], 'depth': state.get('depth', 'short'),
                   'context': state.get('context', {}), 'objective': user.get('objective_id'),
                   'answer': user['text'], 'reply': minimal}


def replay(case):
    request = {'profile': case['profile'], 'depth': case['depth']}
    validated = validate_turn(case['reply'], request, {})
    chat = ChatSession(load_bank(), case['depth'], synthetic=True)
    chat.architecture_v2 = True
    chat.fn.strategy = 'model_led_fn'
    chat.profile = case['profile']
    chat.context.update(case['context'])
    chat.objective = case['objective']
    before_coverage = dict(chat.fn.coverage)
    calls = []
    provider = MockProvider(lambda *_: calls.append(True) or validated)
    chat.send(case['answer'], ChatClient(provider=provider))
    candidate = next((row for row in chat.messages if row.get('role') == 'respondent'
                      and row.get('text') == case['answer']), None)
    assert candidate and candidate['evidence_status'] == 'candidate_unreviewed'
    assert candidate['id'] not in {row['id'] for row in chat.active_evidence()}
    assert chat.fn.coverage == before_coverage
    assert chat.messages[-1]['text'] == validated['reply']
    assert len(calls) == 1
    return {'historical_failure':case['failure'], 'revision':case['revision'],
            'accepted':True, 'candidate_unreviewed':True, 'calls':len(calls)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True, help='Read-only path to the saved synthetic session database.')
    args = parser.parse_args()
    cases = list(load_failures(args.database))
    if len(cases) != 2 or {row['failure'] for row in cases} != {'evidence_validation', 'schema_validation'}:
        raise SystemExit('Expected the two recorded organisational validator failures were not found.')
    print(json.dumps([replay(case) for case in cases], indent=2))


if __name__ == '__main__':
    main()
