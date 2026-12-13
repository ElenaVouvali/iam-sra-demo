#!/usr/bin/env python3
"""Explicit one-turn hosted synthetic probe. May incur charges; never runs in CI."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
from hashlib import sha256

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execute-authorised-synthetic-call', action='store_true', required=True)
    p.add_argument('--retrieval', action='store_true')
    p.add_argument('--output', default='.runtime/hosted-smoke/trace.json')
    a = p.parse_args()
    from iam_sra.inference import make_provider
    from iam_sra.chat_client import ChatClient
    from iam_sra.chat_session import ChatSession
    from iam_sra.readiness_bank import load_bank
    from iam_sra.execution_trace import SCHEMA, replay
    from iam_sra.knowledge_tool import load_shareable_collection

    provider = make_provider()
    if provider is None or provider.name not in {'openai', 'anthropic'} or provider.usage_mode == 'approved_research':
        p.error('Configure a hosted synthetic usage mode explicitly.')
    if a.retrieval:
        collection = load_shareable_collection()
        configured = os.getenv('IAM_SHAREABLE_KNOWLEDGE_FILE', '')
        fixture = ROOT / 'eval/observable-assistant/knowledge.json'
        if (not collection or not configured
                or sha256(Path(configured).read_bytes()).digest() != sha256(fixture.read_bytes()).digest()):
            p.error('Configure the versioned fictional evaluation catalogue and its hash. No real-source substitution.')
    path = (ROOT / a.output).resolve()
    if not path.is_relative_to(ROOT / '.runtime'):
        p.error('Keep private smoke artifacts under this worktree .runtime directory.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.stat().st_mode & 0o077:
        p.error('The output directory must be owner-only (0700).')
    # Fail before any provider request if a previous artifact would be overwritten.
    if path.exists():
        p.error('Use a new output path; retain the earlier evidence.')
    os.environ.update(IAM_CHAT_ENV='development', IAM_CHAT_DEV_TRACE_ENABLED='1', IAM_CHAT_DEV_TRACE_DETAIL='full_synthetic')
    os.environ.setdefault('IAM_CHAT_DEV_TRACE_TOKEN', secrets.token_urlsafe(40))
    # Explicit fixture setup, not fabricated prior respondent evidence. The real
    # send() below performs screening, generation, validation and recording.
    chat = ChatSession(load_bank(), synthetic=True)
    chat.architecture_v2 = True
    chat.fn.strategy = 'model_led_fn'
    chat.profile = 'citizen'
    chat.context['city'] = 'Coimbra'
    chat.objective = 'open_priorities'
    client = ChatClient(provider=provider)
    question = ('In the fictional evaluation catalogue, what does the fictional Coimbra plan propose about medical sample deliveries? Please consult that catalogue.'
                if a.retrieval else 'Would drones necessarily use less energy than electric vans?')
    chat.send(question, client)
    trace = {'schema_version': SCHEMA, 'synthetic': True, 'fixture_setup': True, 'turns': chat.execution_turns}
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(trace, stream, ensure_ascii=False, indent=2)
    turn = trace['turns'][-1]
    retrievals = sum(e['counters'].get('retrievals', 0) for e in turn['events'])
    validation = replay(turn)
    found = any(e['stage'] == 'retrieval.result' and e['reason'] in {'retrieved', 'only_general_background'} for e in turn['events'])
    report = {'synthetic': True, 'model': provider.model, 'trace': str(path), 'outcome': turn['outcome'],
              'retrieval_requested': a.retrieval, 'retrieval_calls': retrievals, 'metrics': client.last_metrics,
              'offline_replay': validation, 'usage': provider.budget.snapshot(),
              'limit': 'One real turn is not complete-interview or semantic-quality validation.'}
    print(json.dumps(report, indent=2))
    if turn['outcome'] != 'passed' or validation['status'] != 'passed' or a.retrieval and not found:
        raise SystemExit('Smoke checks failed; inspect the private trace. Do not retry blindly.')


if __name__ == '__main__':
    main()
