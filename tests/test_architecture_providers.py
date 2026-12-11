import json
from types import SimpleNamespace as NS
import time

import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.inference import HostedProvider, MockProvider, UsageBudget


@pytest.mark.parametrize('name', ['openai', 'anthropic', 'mock'])
def test_structured_provider_contract_without_network(name):
    seen = []
    def create(**kwargs):
        seen.append(kwargs)
        usage = NS(input_tokens=12, output_tokens=4)
        if name == 'openai':
            return NS(status='completed', output=[NS(type='message', content=[])], output_text='{"ok":true}', usage=usage)
        return NS(stop_reason='end_turn', content=[NS(type='text', text='{"ok":true}')], usage=usage)
    sdk = NS(responses=NS(create=create), messages=NS(create=create))
    sdk.with_options = lambda **kwargs: sdk
    provider = (MockProvider(lambda *args: {'ok': True}) if name == 'mock' else
                HostedProvider(name, 'fixture-model', sdk, UsageBudget(5, 4000, 4000)))
    schema = {'type':'object', 'properties':{'ok':{'type':'boolean'}}, 'required':['ok']}
    result = provider.generate('Reply safely.', 'Synthetic prompt.', schema=schema,
                               max_tokens=50, deadline=time.monotonic()+2)
    assert json.loads(result.text) == {'ok': True}
    if name == 'openai':
        assert seen[0]['store'] is False
        assert seen[0]['text']['format']['strict'] is True
    elif name == 'anthropic':
        assert seen[0]['output_config']['format']['schema']['additionalProperties'] is False
    if seen:
        assert result.input_tokens == 12


def test_budget_limits_window_and_total():
    quota = UsageBudget(1, 200, 300)
    quota.reserve(100)
    with pytest.raises(AssessmentError) as error:
        quota.reserve(100)
    assert error.value.code == 'service_busy'
    with pytest.raises(AssessmentError) as error:
        quota.reserve(201)
    assert error.value.code == 'budget'


def test_hosted_opt_in_is_required_before_sdk_construction(monkeypatch):
    from iam_sra.inference import make_provider
    monkeypatch.setenv('IAM_LLM_PROVIDER','openai')
    monkeypatch.delenv('IAM_SRA_HOSTED_SYNTHETIC_OPT_IN', raising=False)
    with pytest.raises(ValueError, match='synthetic'):
        make_provider()


def test_hosted_retries_429_within_budget_and_never_uses_an_error_body(monkeypatch):
    from iam_sra.inference import Generation
    budget = UsageBudget(3, 5000, 5000)
    provider = HostedProvider('openai', 'fixture-model', None, budget)
    attempts = []
    class Busy(Exception):
        status_code = 429
        response = NS(headers={'retry-after': '0.25'})
    def send(*args):
        attempts.append(args)
        if len(attempts) == 1:
            raise Busy('provider body must stay private')
        return Generation('An example reply.', 15, 5)
    monkeypatch.setattr(provider, '_send', send)
    assert provider.generate('Answer.', 'Synthetic question.', max_tokens=50,
                             deadline=time.monotonic()+2).output_tokens == 5
    assert budget.snapshot()['attempted_calls'] == 2


def test_private_input_is_screened_before_hosted_sdk_or_budget(monkeypatch):
    from iam_sra.privacy import PrivacyError
    budget = UsageBudget(3, 5000, 5000)
    provider = HostedProvider('anthropic', 'fixture-model', None, budget)
    with pytest.raises(PrivacyError):
        provider.generate('Answer safely.', 'My email is someone@example.invalid.', max_tokens=50,
                          deadline=time.monotonic()+2)
    assert budget.snapshot()['attempted_calls'] == 0


def test_hosted_tools_normalise_calls_without_executing_them():
    def create(**kwargs):
        assert kwargs['tools'][0]['type'] == 'function'
        assert kwargs['store'] is False
        return NS(status='completed', usage=NS(input_tokens=12, output_tokens=4), output_text='',
                  output=[NS(type='function_call', call_id='test-call', name='knowledge',
                             arguments='{"query":"medical specimens"}',
                             model_dump=lambda **_: {'type':'function_call','call_id':'test-call','name':'knowledge',
                                                      'arguments':'{"query":"medical specimens"}'})])
    sdk = NS(responses=NS(create=create))
    sdk.with_options = lambda **kwargs: sdk
    model = HostedProvider('openai', 'fixture-model', sdk, UsageBudget(4, 4000, 4000))
    result = model.generate('Answer.', 'An example.', deadline=time.monotonic()+2, max_tokens=80,
        tools=[{'name':'knowledge','description':'Find reference material.','parameters':{'type':'object'}}])
    assert result.tool_calls == ({'id':'test-call', 'name':'knowledge', 'arguments':{'query':'medical specimens'}},)


def test_usage_snapshot_uses_configured_rates_for_estimated_spend():
    from iam_sra.inference import Generation
    budget = UsageBudget(2, 4000, 100000, prices=(1, 4))
    budget.reserve(2000)
    budget.record(Generation('Reply.', input_tokens=1000, output_tokens=250))
    usage = budget.snapshot()
    assert usage['estimated_usage_usd'] == pytest.approx(.002)
    assert usage['attempts_last_minute'] == 1
    assert usage['reserved_tokens_last_minute'] == 2000
