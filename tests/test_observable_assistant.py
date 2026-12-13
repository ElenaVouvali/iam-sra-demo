"""Synthetic execution boundaries; real detector checks are marked separately."""
import json
from uuid import uuid4
import pytest
from test_natural_conversation import session, response
from iam_sra.chat_client import ChatClient
from iam_sra.inference import MockProvider

@pytest.fixture
def debug(monkeypatch):
    monkeypatch.setenv('IAM_CHAT_ENV','development')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_ENABLED','1')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_DETAIL','full_synthetic')
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_TOKEN','synthetic-developer-credential-32-characters')


def test_trace_observes_one_actual_call_and_separate_outbound_context(debug):
    s=session()
    client=ChatClient(provider=MockProvider(lambda *_:response('It depends on the route and load.')))
    s.send('Would drones use less energy?',client)
    t=s.execution_turns[-1]
    assert t['counters']['model_generations']==1
    assert [e['stage'] for e in t['events']].count('provider.request')==1
    assert any(e['stage']=='verify' and e['outcome']=='not_run' for e in t['events'])
    for key in ('context.build','prompt.build','interpretation','state.commit','reply'):
        assert any(e['stage']==key and e['content_status']=='screened' for e in t['events']),key
    assert 'execution_turns' not in s.view() and 'execution_turns' not in s.export()


def test_disabled_trace_does_not_collect_prompts(monkeypatch):
    monkeypatch.delenv('IAM_CHAT_DEV_TRACE_ENABLED',raising=False)
    s=session();s.send('Hello.',ChatClient(provider=MockProvider(lambda *_:response('Hello.'))))
    assert not getattr(s,'execution_turns',[])


def test_trace_metadata_mode_never_collects_content(debug,monkeypatch):
    monkeypatch.setenv('IAM_CHAT_DEV_TRACE_DETAIL','metadata')
    s=session();s.send('Noise worries me.',ChatClient(provider=MockProvider(lambda *_:response('Thank you.'))))
    assert all(not e['data'] for e in s.execution_turns[-1]['events'])


def test_trace_failure_does_not_claim_success(debug):
    s=session()
    s.send('Could you clarify?',ChatClient(provider=MockProvider()))
    t=s.execution_turns[-1]
    assert any(e['stage']=='provider.response' and e['outcome']=='failed' for e in t['events'])
    assert t['counters']['model_generations']==1


def test_offline_replay_does_not_call_provider_or_mutate_session(debug):
    from copy import deepcopy
    from iam_sra.execution_trace import replay
    s=session();s.send('What is a drone?',ChatClient(provider=MockProvider(lambda *_:response('An aircraft without a pilot inside.'))))
    before=deepcopy(s.messages)
    r=replay(s.execution_turns[-1])
    assert r['network_calls']==0 and r['status']=='passed'
    assert s.messages==before
