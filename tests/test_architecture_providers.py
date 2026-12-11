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
