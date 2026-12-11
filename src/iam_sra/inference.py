"""Backend-only generation contract. Local Qwen retains its token and lease path."""
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
import json
import math
import os
from threading import Lock
import time
from typing import Protocol

from .assessment import AssessmentError
from .privacy import require_safe_data


cancellation = ContextVar('inference_cancellation', default=None)


def check_cancellation(deadline):
    signal = cancellation.get()
    if time.monotonic() >= deadline or (signal is not None and signal.is_set()):
        raise AssessmentError('Model request timed out or was cancelled.', code='timeout')


@dataclass(frozen=True)
class Generation:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: tuple = ()
    latency_seconds: float = 0


class InferenceProvider(Protocol):
    name: str
    model: str
    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline) -> Generation: ...


def strict_schema(value):
    """Project Pydantic schemas onto the common hosted structured-output subset."""
    if isinstance(value, list):
        return [strict_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {k: strict_schema(v) for k, v in value.items() if k not in {
        'default', 'minLength', 'maxLength', 'minimum', 'maximum', 'minItems', 'maxItems'}}
    if 'properties' in value:
        # Names under properties and definitions are field names, not schema keywords.
        result['properties'] = {k: strict_schema(v) for k, v in value['properties'].items()}
        result['required'] = list(result['properties'])
        result['additionalProperties'] = False
    return result


class UsageBudget:
    """Process-wide rolling reservations and cumulative ceiling, including retries."""
    def __init__(self, rpm, tpm, total, prices=None):
        if min(rpm, tpm, total) <= 0:
            raise ValueError('Hosted inference needs positive request and token limits.')
        if prices and any(not math.isfinite(price) or price < 0 for price in prices):
            raise ValueError('Hosted cost estimates need finite nonnegative prices.')
        self.prices = prices
        self.rpm, self.tpm, self.total = rpm, tpm, total
        self.window = deque()
        self.reserved = 0
        self.input_tokens = self.output_tokens = self.calls = 0
        self.lock = Lock()

    def reserve(self, amount):
        now = time.monotonic()
        with self.lock:
            while self.window and now - self.window[0][0] >= 60:
                self.window.popleft()
            if self.reserved + amount > self.total:
                raise AssessmentError('Hosted test token budget reached.', code='budget')
            if len(self.window) >= self.rpm or sum(n for _, n in self.window) + amount > self.tpm:
                raise AssessmentError('Hosted request limit reached. Try again shortly.', code='service_busy')
            self.reserved += amount
            self.window.append((now, amount))
            self.calls += 1

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            recent = [amount for started, amount in self.window if now-started < 60]
            return {'attempted_calls': self.calls, 'reserved_test_tokens': self.reserved,
                    'provider_input_tokens': self.input_tokens, 'provider_output_tokens': self.output_tokens,
                    'test_token_limit': self.total,
                    'attempts_last_minute': len(recent), 'reserved_tokens_last_minute': sum(recent),
                    'requests_per_minute_limit': self.rpm, 'tokens_per_minute_limit': self.tpm,
                    'estimated_usage_usd': (sum(t*p for t,p in zip(
                        (self.input_tokens, self.output_tokens), self.prices))/1_000_000 if self.prices else None)}

    def record(self, generation):
        with self.lock:
            self.input_tokens += generation.input_tokens
            self.output_tokens += generation.output_tokens


class HostedProvider:
    def __init__(self, name, model, sdk, budget):
        self.name, self.model, self.sdk, self.budget = name, model, sdk, budget

    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline):
        require_safe_data({'system': system, 'prompt': prompt, 'schema': schema, 'tools': list(tools)})
        structure = strict_schema(schema) if schema is not None else None
        # Reserve conservatively by UTF-8 bytes plus the output allowance. Usage
        # returned by the SDK is measured separately for evaluation.
        amount = len(json.dumps([system, prompt, structure, tools], ensure_ascii=False).encode()) + max_tokens
        started = time.monotonic()
        for attempt in range(2):
            check_cancellation(deadline)
            remaining = deadline - time.monotonic()
            self.budget.reserve(amount)
            try:
                generation = self._send(system, prompt, structure, tools, max_tokens, remaining)
            except AssessmentError:
                raise
            except Exception as exc:
                status = getattr(exc, 'status_code', None)
                if status in {429, 502, 503, 504} and attempt == 0:
                    headers = getattr(getattr(exc, 'response', None), 'headers', {})
                    try:
                        delay = max(.25, float(headers.get('retry-after', '.5')))
                    except (ValueError, TypeError):
                        delay = .5
                    if delay <= 2 and deadline - time.monotonic() > delay:
                        signal = cancellation.get()
                        if signal is None:
                            time.sleep(delay)
                        else:
                            signal.wait(delay)
                        continue
                code = ('service_busy' if status == 429 else 'timeout' if 'Timeout' in type(exc).__name__
                        else 'transport')
                raise AssessmentError('The model service request could not complete.', code=code) from None
            self.budget.record(generation)
            require_safe_data({'text': generation.text, 'tool_calls': list(generation.tool_calls)})
            check_cancellation(deadline)
            return Generation(generation.text, generation.input_tokens, generation.output_tokens,
                              generation.tool_calls, time.monotonic() - started)
        raise AssertionError('unreachable')

    def _send(self, system, prompt, schema, tools, maximum, timeout):
        client = self.sdk.with_options(timeout=timeout, max_retries=0)
        if self.name == 'openai':
            options = {}
            if schema is not None:
                options['text'] = {'format': {'type': 'json_schema', 'name': 'iam_sraa',
                                              'schema': schema, 'strict': True}}
            if tools:
                options['tools'] = [{'type': 'function', **tool} for tool in tools]
            reply = client.responses.create(model=self.model, instructions=system, input=prompt,
                                            max_output_tokens=maximum, store=False, **options)
            if reply.status != 'completed':
                raise AssessmentError('Incomplete model response.', code='truncated')
            calls = tuple({'id': item.call_id, 'name': item.name, 'arguments': json.loads(item.arguments)}
                          for item in reply.output if item.type == 'function_call')
            if any(getattr(part, 'type', None) == 'refusal' for item in reply.output
                   for part in getattr(item, 'content', ())):
                raise AssessmentError('Model could not answer this request.', code='refusal')
            usage = reply.usage
            return Generation(reply.output_text or '', getattr(usage, 'input_tokens', 0),
                              getattr(usage, 'output_tokens', 0), calls)

        options = {}
        if schema is not None:
            options['output_config'] = {'format': {'type': 'json_schema', 'schema': schema}}
        if tools:
            options['tools'] = [{'name': tool['name'], 'description': tool['description'],
                                 'input_schema': tool['parameters']} for tool in tools]
        reply = client.messages.create(model=self.model, system=system,
                                       messages=[{'role': 'user', 'content': prompt}], max_tokens=maximum, **options)
        if reply.stop_reason not in {'end_turn', 'tool_use'}:
            raise AssessmentError('Incomplete model response.', code='truncated')
        calls = tuple({'id': item.id, 'name': item.name, 'arguments': item.input}
                      for item in reply.content if item.type == 'tool_use')
        return Generation(''.join(item.text for item in reply.content if item.type == 'text'),
                          reply.usage.input_tokens, reply.usage.output_tokens, calls)


class MockProvider:
    """Scripted wire backend for offline tests. An empty script fails closed."""
    name, model = 'mock', 'scripted'
    def __init__(self, respond=None):
        self.respond = respond

    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline):
        require_safe_data({'system': system, 'prompt': prompt, 'schema': schema, 'tools': list(tools)})
        check_cancellation(deadline)
        if self.respond is None:
            raise AssessmentError('No synthetic mock script is configured.', code='transport')
        answer = self.respond(system, prompt, schema)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        require_safe_data(text)
        return Generation(text)


def make_provider():
    name = os.getenv('IAM_LLM_PROVIDER', 'local').lower()
    if name == 'local':
        return None  # ConversationClient uses the existing local adapter.
    if name == 'mock':
        if os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL') != '1':
            raise ValueError('Mock inference requires synthetic-rehearsal configuration.')
        from .mock_interviewer import demo_response
        return MockProvider(demo_response)
    if name not in {'openai', 'anthropic'}:
        raise ValueError('Unsupported IAM_LLM_PROVIDER.')
    if os.getenv('IAM_SRA_HOSTED_SYNTHETIC_OPT_IN') != '1' or os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL') != '1':
        raise ValueError('Hosted inference requires explicit synthetic-test configuration.')
    model = os.environ.get(f'IAM_{name.upper()}_MODEL')
    if not model or not os.environ.get(f'{name.upper()}_API_KEY'):
        raise ValueError('Configure the backend API key and model identifier.')
    price_input = os.getenv('IAM_LLM_INPUT_USD_PER_MILLION_TOKENS')
    price_output = os.getenv('IAM_LLM_OUTPUT_USD_PER_MILLION_TOKENS')
    if bool(price_input) != bool(price_output):
        raise ValueError('Set both hosted usage-estimate prices or neither.')
    prices = (float(price_input), float(price_output)) if price_input and price_output else None
    budget = UsageBudget(int(os.getenv('IAM_LLM_RPM', '10')), int(os.getenv('IAM_LLM_TPM', '120000')),
                         int(os.getenv('IAM_LLM_TEST_TOKEN_BUDGET', '0')), prices=prices)
    if name == 'openai':
        from openai import OpenAI
        sdk = OpenAI(max_retries=0)
    else:
        from anthropic import Anthropic
        sdk = Anthropic(max_retries=0)
    return HostedProvider(name, model, sdk, budget)
