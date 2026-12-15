"""Backend-only generation contract. Local Qwen retains its token and lease path."""
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
import json
import math
import os
import re
from threading import Lock
import time
from typing import Protocol

from .assessment import AssessmentError
from .privacy import require_safe_data
from .execution_trace import emit


cancellation = ContextVar('inference_cancellation', default=None)
interview_identity = ContextVar('interview_identity', default='unbound')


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
    continuation: tuple = ()
    resolved_model: str | None = None
    response_id: str | None = None
    rate_limit_headers: dict | None = None


RATE_LIMIT_HEADER_NAMES = frozenset({
    'x-ratelimit-limit-requests', 'x-ratelimit-limit-tokens',
    'x-ratelimit-remaining-requests', 'x-ratelimit-remaining-tokens',
    'x-ratelimit-reset-requests', 'x-ratelimit-reset-tokens',
    'x-ratelimit-limit-project-tokens', 'x-ratelimit-remaining-project-tokens',
    'x-ratelimit-reset-project-tokens', 'retry-after',
})


def safe_rate_limit_headers(headers):
    """Retain only numeric provider throttling metadata, never arbitrary headers."""
    if headers is None:
        return None
    found = {}
    for key, value in headers.items():
        name = str(key).lower()
        if name in RATE_LIMIT_HEADER_NAMES:
            found[name] = str(value)[:80]
    return found or None


class InferenceProvider(Protocol):
    name: str
    model: str
    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline, history=()) -> Generation: ...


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
    def __init__(self, rpm, tpm, total, prices=None, *, max_requests=200, interview_requests=60,
                 max_output=2400, daily_tokens=None, journal=None, candidate_budget_id=None,
                 candidate_max_requests=None, candidate_max_units=None, candidate_max_usd=None,
                 candidate_input_usd_per_million=None, candidate_output_usd_per_million=None):
        if min(rpm, tpm, total) <= 0:
            raise ValueError('Hosted inference needs positive request and token limits.')
        if prices and any(not math.isfinite(price) or price < 0 for price in prices):
            raise ValueError('Hosted cost estimates need finite nonnegative prices.')
        if min(max_requests, interview_requests, max_output, (total if daily_tokens is None else daily_tokens)) <= 0:
            raise ValueError('All hosted limits must be positive.')
        self.max_requests, self.interview_requests, self.max_output = max_requests, interview_requests, max_output
        self.daily_tokens, self.journal = (total if daily_tokens is None else daily_tokens), journal
        candidate_values = (candidate_max_requests, candidate_max_units, candidate_max_usd,
                            candidate_input_usd_per_million, candidate_output_usd_per_million)
        if candidate_budget_id is not None:
            if (not re.fullmatch(r'[A-Za-z0-9._-]{1,80}', candidate_budget_id) or not journal
                    or any(value is None for value in candidate_values)
                    or any(not math.isfinite(float(value)) for value in candidate_values)
                    or candidate_max_requests <= 0 or candidate_max_units <= 0 or candidate_max_usd <= 0
                    or candidate_input_usd_per_million <= 0 or candidate_output_usd_per_million <= 0):
                raise ValueError('Candidate spending limits require a valid allocation, shared journal, request/unit/USD ceilings and pricing.')
        elif any(value is not None for value in candidate_values):
            raise ValueError('Candidate spending limits require an allocation ID.')
        self.candidate_budget_id = candidate_budget_id
        self.candidate_max_requests = candidate_max_requests
        self.candidate_max_units = candidate_max_units
        self.candidate_max_usd = candidate_max_usd
        self.candidate_input_usd_per_million = candidate_input_usd_per_million
        self.candidate_output_usd_per_million = candidate_output_usd_per_million
        self.interview_calls = {}
        self.day = time.strftime('%Y-%m-%d', time.gmtime())
        self.day_tokens = 0
        if journal:
            from pathlib import Path
            import sqlite3
            path = Path(journal)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            if path.stat().st_mode & 0o077:
                raise ValueError('Usage journal must be owner-only.')
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE IF NOT EXISTS reservations (day TEXT, interview TEXT, tokens INTEGER)')
                # Durable rolling reservations coordinate candidate API worker
                # processes that share this journal. The live FN 3.0 process
                # does not yet write this table, so this alone is not an
                # aggregate limiter while that process remains unchanged.
                db.execute('''CREATE TABLE IF NOT EXISTS rolling_reservations
                    (reserved_at REAL NOT NULL, interview TEXT NOT NULL, units INTEGER NOT NULL)''')
                db.execute('CREATE INDEX IF NOT EXISTS rolling_reservations_time ON rolling_reservations(reserved_at)')
                if candidate_budget_id is not None:
                    db.execute('''CREATE TABLE IF NOT EXISTS candidate_budget_reservations
                        (allocation TEXT NOT NULL, request_id TEXT PRIMARY KEY, reserved_at REAL NOT NULL,
                         units INTEGER NOT NULL, reserved_usd REAL NOT NULL)''')
                    db.execute('CREATE INDEX IF NOT EXISTS candidate_budget_scope ON candidate_budget_reservations(allocation)')
        self.prices = prices
        self.rpm, self.tpm, self.total = rpm, tpm, total
        self.window = deque()
        self.reserved = 0
        self.input_tokens = self.output_tokens = self.calls = 0
        self.lock = Lock()

    def reserve(self, amount, *, request_bytes=None, output_tokens=0):
        now = time.monotonic()
        with self.lock:
            identity = interview_identity.get()
            day = time.strftime('%Y-%m-%d', time.gmtime())
            if day != self.day:
                self.day, self.day_tokens = day, 0
            if (self.calls >= self.max_requests or self.interview_calls.get(identity, 0) >= self.interview_requests
                    or self.day_tokens + amount > self.daily_tokens):
                raise AssessmentError('Hosted usage ceiling reached.', code='budget')
            while self.window and now - self.window[0][0] >= 60:
                self.window.popleft()
            if self.reserved + amount > self.total:
                raise AssessmentError('Hosted test token budget reached.', code='budget')
            candidate_request_id = None
            if self.journal:
                import sqlite3
                with sqlite3.connect(self.journal, timeout=5) as db:
                    db.execute('BEGIN IMMEDIATE')
                    # Wall-clock timestamps are shared by workers and survive
                    # process restarts. BEGIN IMMEDIATE makes the check and
                    # reservation atomic across concurrent processes.
                    wall_now = time.time()
                    cutoff = wall_now - 60
                    db.execute('DELETE FROM rolling_reservations WHERE reserved_at < ?', (cutoff,))
                    recent_count, recent_units = db.execute(
                        'SELECT COUNT(*), COALESCE(SUM(units),0) FROM rolling_reservations WHERE reserved_at >= ?',
                        (cutoff,)).fetchone()
                    if recent_count >= self.rpm or recent_units + amount > self.tpm:
                        raise AssessmentError('Hosted request limit reached. Try again shortly.', code='service_busy')
                    total, requests = db.execute('SELECT COALESCE(SUM(tokens),0), COUNT(*) FROM reservations').fetchone()
                    used = db.execute('SELECT COALESCE(SUM(tokens),0) FROM reservations WHERE day=?', (day,)).fetchone()[0]
                    count = db.execute('SELECT COUNT(*) FROM reservations WHERE interview=?', (identity,)).fetchone()[0]
                    if (total + amount > self.total or requests >= self.max_requests or count >= self.interview_requests
                            or used + amount > self.daily_tokens):
                        raise AssessmentError('Durable hosted usage ceiling reached.', code='budget')
                    if self.candidate_budget_id is not None:
                        # UTF-8 bytes conservatively bound input tokens. Add API framing,
                        # use GPT-5.6 Sol's long-context 30-minute cache-write ceiling,
                        # reserve the complete output allowance, then add a 25% margin.
                        input_ceiling = int(request_bytes or 0) + 1024
                        cost = ((input_ceiling * self.candidate_input_usd_per_million
                                 + output_tokens * self.candidate_output_usd_per_million)
                                / 1_000_000 * 1.25)
                        candidate_count, candidate_units, candidate_usd = db.execute(
                            'SELECT COUNT(*), COALESCE(SUM(units),0), COALESCE(SUM(reserved_usd),0) '
                            'FROM candidate_budget_reservations WHERE allocation=?',
                            (self.candidate_budget_id,)).fetchone()
                        if candidate_count >= self.candidate_max_requests:
                            raise AssessmentError('Candidate request allowance exhausted.', code='budget')
                        if candidate_units + amount > self.candidate_max_units:
                            raise AssessmentError('Candidate reservation allowance exhausted.', code='budget')
                        if candidate_usd + cost > self.candidate_max_usd:
                            raise AssessmentError('Candidate spending reservation would exceed its authorised USD ceiling.', code='budget')
                        from uuid import uuid4
                        candidate_request_id = uuid4().hex
                        db.execute('INSERT INTO candidate_budget_reservations VALUES (?,?,?,?,?)',
                                   (self.candidate_budget_id, candidate_request_id, wall_now, amount, cost))
                    db.execute('INSERT INTO reservations VALUES (?,?,?)', (day, identity, amount))
                    db.execute('INSERT INTO rolling_reservations VALUES (?,?,?)', (wall_now, identity, amount))
            elif len(self.window) >= self.rpm or sum(n for _, n in self.window) + amount > self.tpm:
                raise AssessmentError('Hosted request limit reached. Try again shortly.', code='service_busy')
            self.interview_calls[identity] = self.interview_calls.get(identity, 0) + 1
            self.day_tokens += amount
            self.reserved += amount
            self.window.append((now, amount))
            self.calls += 1
            return candidate_request_id

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            recent = [amount for started, amount in self.window if now-started < 60]
            shared_recent = None
            if self.journal:
                import sqlite3
                cutoff = time.time() - 60
                with sqlite3.connect(self.journal, timeout=5) as db:
                    row = db.execute('SELECT COUNT(*), COALESCE(SUM(units),0) FROM rolling_reservations WHERE reserved_at >= ?',
                                     (cutoff,)).fetchone()
                    shared_recent = {'attempts': row[0], 'reserved_units': row[1]}
            return {'attempted_calls': self.calls, 'reserved_test_tokens': self.reserved,
                    'provider_input_tokens': self.input_tokens, 'provider_output_tokens': self.output_tokens,
                    'test_token_limit': self.total,
                    'attempts_last_minute': shared_recent['attempts'] if shared_recent else len(recent),
                    'reserved_tokens_last_minute': shared_recent['reserved_units'] if shared_recent else sum(recent),
                    'rolling_window_scope': 'shared_journal' if shared_recent else 'process',
                    'candidate_budget': self._candidate_snapshot(),
                    'requests_per_minute_limit': self.rpm, 'tokens_per_minute_limit': self.tpm,
                    'estimated_usage_usd': (sum(t*p for t,p in zip(
                        (self.input_tokens, self.output_tokens), self.prices))/1_000_000 if self.prices else None)}

    def _candidate_snapshot(self):
        if not self.candidate_budget_id:
            return None
        import sqlite3
        with sqlite3.connect(self.journal, timeout=5) as db:
            row = db.execute('SELECT COUNT(*), COALESCE(SUM(units),0), COALESCE(SUM(reserved_usd),0) '
                             'FROM candidate_budget_reservations WHERE allocation=?',
                             (self.candidate_budget_id,)).fetchone()
        return {'allocation': self.candidate_budget_id, 'reserved_attempts': row[0],
                'max_attempts': self.candidate_max_requests, 'reserved_units': row[1],
                'max_units': self.candidate_max_units, 'reserved_usd': round(row[2], 6),
                'max_usd': self.candidate_max_usd}

    def record(self, generation, *, candidate_request_id=None):
        with self.lock:
            self.input_tokens += generation.input_tokens
            self.output_tokens += generation.output_tokens
            if candidate_request_id is not None and generation.input_tokens > 0:
                actual_ceiling = ((generation.input_tokens * self.candidate_input_usd_per_million
                                   + generation.output_tokens * self.candidate_output_usd_per_million)
                                  / 1_000_000 * 1.25)
                import sqlite3
                with sqlite3.connect(self.journal, timeout=5) as db:
                    # Ambiguous failures retain their full reservation; only
                    # a completed response is settled against provider usage.
                    db.execute('UPDATE candidate_budget_reservations SET reserved_usd=? WHERE request_id=?',
                               (actual_ceiling, candidate_request_id))


def screen_generation_request(system, prompt, schema, tools, history):
    """Screen semantic content, preserving the existing controller-ID boundary.

    SDK-issued call IDs and encrypted reasoning are opaque transport fields,
    never respondent evidence or persistent diagnostics. All message content,
    tool arguments and returned source text still pass mandatory screening.
    """
    # System instructions are trusted application code. Screen participant and
    # retrieved content in the request body/history, not static prompt text.
    require_safe_data({'user': prompt, 'schema': schema,
        'tool_definitions': [{'name': tool['name'], 'description': tool['description'],
                              'schema': tool['parameters']} for tool in tools]})
    for item in history:
        if 'content' in item:
            content = item['content']
            if isinstance(content, str):
                require_safe_data({'user': content})
            else:
                for block in content:
                    if block.get('type') == 'tool_use':
                        require_safe_data(block['input'])
                    elif block.get('type') == 'tool_result':
                        require_safe_data(block['content'])
                    elif 'text' in block:
                        require_safe_data(block['text'])
                    else:
                        require_safe_data(block)
        elif item.get('type') == 'function_call':
            require_safe_data(item['arguments'])
        elif item.get('type') == 'function_call_output':
            require_safe_data(item['output'])
        elif item.get('type') != 'reasoning':
            require_safe_data(item)


class HostedProvider:
    def __init__(self, name, model, sdk, budget):
        self.name, self.model, self.sdk, self.budget = name, model, sdk, budget

    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline, history=()):
        if not 1 <= max_tokens <= self.budget.max_output:
            raise AssessmentError('Output allowance exceeds the configured limit.', code='budget')
        screen_generation_request(system, prompt, schema, tools, history)
        structure = strict_schema(schema) if schema is not None else None
        # Reserve conservatively by UTF-8 bytes plus the output allowance. Usage
        # returned by the SDK is measured separately for evaluation.
        request_bytes = len(json.dumps([system, prompt, structure, tools, history], ensure_ascii=False).encode())
        amount = request_bytes + max_tokens
        started = time.monotonic()
        for attempt in range(2):
            check_cancellation(deadline)
            remaining = deadline - time.monotonic()
            if amount > self.budget.tpm:
                raise AssessmentError('This request exceeds the authorised per-minute capacity.', code='budget', field='request_size')
            while True:
                check_cancellation(deadline)
                try:
                    reservation_id = self.budget.reserve(amount, request_bytes=request_bytes, output_tokens=max_tokens)
                    break
                except AssessmentError as exc:
                    if exc.code != 'service_busy':
                        raise
                    # Wait for the shared rolling window, never raise its limits
                    # or submit another provider request to work around it.
                    emit('provider.rate_wait', data={'scope':'shared_local_window'})
                    if deadline - time.monotonic() <= 1:
                        raise AssessmentError('The authorised rate window did not clear before the deadline.', code='service_busy') from None
                    time.sleep(min(1, deadline-time.monotonic()))
            remaining = deadline - time.monotonic()
            emit('provider.http_request',data={'provider':self.name,'model':self.model,'attempt':attempt,
                 'output_limit':max_tokens},http_attempts=1,reserved_tokens=amount,retry_attempts=int(attempt>0))
            try:
                generation = (self._send(system, prompt, structure, tools, max_tokens, remaining, history) if history
                              else self._send(system, prompt, structure, tools, max_tokens, remaining))
            except AssessmentError:
                raise
            except Exception as exc:
                from .exception_diagnostics import report, category
                report(exc,stage='provider.http_response',operation='HostedProvider.generate',provider=self,
                       recovery_attempted=attempt==0 and getattr(exc,'status_code',None) in {429,502,503,504})
                status = getattr(exc, 'status_code', None)
                if status is None and category(exc)=='unexpected_python_exception':
                    raise
                if status in {429, 502, 503, 504} and getattr(exc, 'code', None) != 'insufficient_quota' and attempt == 0:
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
            self.budget.record(generation, candidate_request_id=reservation_id)
            response_data={'attempt':attempt,'seconds':time.monotonic()-started}
            if generation.rate_limit_headers:
                response_data['rate_limit_headers']=generation.rate_limit_headers
            emit('provider.http_response',data=response_data)
            require_safe_data({'text': generation.text, 'tool_calls': list(generation.tool_calls)})
            check_cancellation(deadline)
            return Generation(generation.text, generation.input_tokens, generation.output_tokens,
                              generation.tool_calls, time.monotonic() - started, generation.continuation,
                              generation.resolved_model,generation.response_id,generation.rate_limit_headers)
        raise AssertionError('unreachable')

    def _send(self, system, prompt, schema, tools, maximum, timeout, history=()):
        client = self.sdk.with_options(timeout=timeout, max_retries=0)
        if self.name == 'openai':
            options = {}
            if schema is not None:
                options['text'] = {'format': {'type': 'json_schema', 'name': 'iam_sraa',
                                              'schema': schema, 'strict': True}}
            effort=os.getenv('IAM_OPENAI_REASONING_EFFORT')
            if effort:
                supported=os.getenv('IAM_OPENAI_REASONING_MODELS','').split(',')
                if self.model not in supported or effort not in {'none','minimal','low','medium','high','xhigh'}:
                    raise AssessmentError('Requested reasoning effort is not explicitly enabled for this model.',code='configuration')
                options['reasoning']={'effort':effort}
            if tools:
                options['tools'] = [{'type': 'function', 'name': tool['name'],
                                     'description': tool['description'], 'strict': True,
                                     'parameters': strict_schema(tool['parameters'])} for tool in tools]
                options['include'] = ['reasoning.encrypted_content']
            response = client.responses
            raw_api = getattr(response, 'with_raw_response', None)
            if raw_api is not None and hasattr(raw_api, 'create'):
                raw_reply = raw_api.create(model=self.model, instructions=system,
                    input=list(history) if history else prompt, max_output_tokens=maximum,
                    store=False, **options)
                response_headers = safe_rate_limit_headers(getattr(raw_reply, 'headers', None))
                reply = raw_reply.parse()
            else:
                response_headers = None
                reply = response.create(model=self.model, instructions=system,
                    input=list(history) if history else prompt, max_output_tokens=maximum,
                    store=False, **options)
            if reply.status != 'completed':
                raise AssessmentError('Incomplete model response.', code='truncated')
            calls = tuple({'id': item.call_id, 'name': item.name, 'arguments': json.loads(item.arguments)}
                          for item in reply.output if item.type == 'function_call')
            if any(getattr(part, 'type', None) == 'refusal' for item in reply.output
                   for part in getattr(item, 'content', ())):
                raise AssessmentError('Model could not answer this request.', code='refusal')
            continuation = tuple(item.model_dump(exclude_none=True) for item in reply.output) if calls else ()
            usage = reply.usage
            return Generation(reply.output_text or '', getattr(usage, 'input_tokens', 0),
                              getattr(usage, 'output_tokens', 0), calls, continuation=continuation,
                              resolved_model=getattr(reply,'model',None),response_id=getattr(reply,'id',None),
                              rate_limit_headers=response_headers)

        options = {}
        if schema is not None:
            options['output_config'] = {'format': {'type': 'json_schema', 'schema': schema}}
        if tools:
            options['tools'] = [{'name': tool['name'], 'description': tool['description'],
                                 'input_schema': tool['parameters']} for tool in tools]
        reply = client.messages.create(model=self.model, system=system,
                                       messages=list(history) if history else [{'role': 'user', 'content': prompt}], max_tokens=maximum, **options)
        if reply.stop_reason not in {'end_turn', 'tool_use'}:
            raise AssessmentError('Incomplete model response.', code='truncated')
        calls = tuple({'id': item.id, 'name': item.name, 'arguments': item.input}
                      for item in reply.content if item.type == 'tool_use')
        return Generation(''.join(item.text for item in reply.content if item.type == 'text'),
                          reply.usage.input_tokens, reply.usage.output_tokens, calls,
                          continuation=tuple(item.model_dump(exclude_none=True) for item in reply.content) if calls else ())


class MockProvider:
    """Scripted wire backend for offline tests. An empty script fails closed."""
    name, model = 'mock', 'scripted'
    def __init__(self, respond=None):
        self.respond = respond

    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline, history=()):
        screen_generation_request(system, prompt, schema, tools, history)
        check_cancellation(deadline)
        if self.respond is None:
            raise AssessmentError('No synthetic mock script is configured.', code='configuration')
        answer = self.respond(system, prompt, schema)
        if isinstance(answer, Generation):
            require_safe_data({'text': answer.text, 'tool_calls': list(answer.tool_calls)})
            return answer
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
    usage_mode = os.getenv('IAM_HOSTED_USAGE_MODE', 'synthetic_private')
    if usage_mode not in {'synthetic_private', 'complimentary_synthetic', 'approved_research'}:
        raise ValueError('Unknown hosted usage mode.')
    if usage_mode == 'approved_research':
        if (os.getenv('IAM_RESEARCH_PROCESSING_APPROVED') != '1'
                or os.getenv('IAM_PROVIDER_DATA_SHARING_DISABLED_CONFIRMED') != '1'):
            raise ValueError('Research processing requires institutional approval and disabled data sharing.')
        if os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL') == '1':
            raise ValueError('Research and synthetic usage modes must be configured separately.')
    elif (os.getenv('IAM_SRA_HOSTED_SYNTHETIC_OPT_IN') != '1'
          or os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL') != '1'):
        raise ValueError('Hosted inference requires explicit synthetic-test configuration.')
    if usage_mode == 'complimentary_synthetic':
        if (name != 'openai' or os.getenv('IAM_COMPLIMENTARY_OPERATOR_CONFIRMED') != '1'
                or not os.getenv('IAM_LLM_USAGE_JOURNAL')):
            raise ValueError('Complimentary experiments require an explicit operator confirmation and durable usage journal.')
    model = os.environ.get(f'IAM_{name.upper()}_MODEL')
    if usage_mode == 'complimentary_synthetic' and model not in {'gpt-5.6-sol', 'gpt-5.6-luna'}:
        raise ValueError('This experimental configuration supports only the documented complimentary model candidates.')
    if not model or not os.environ.get(f'{name.upper()}_API_KEY'):
        raise ValueError('Configure the backend API key and model identifier.')
    price_input = os.getenv('IAM_LLM_INPUT_USD_PER_MILLION_TOKENS')
    price_output = os.getenv('IAM_LLM_OUTPUT_USD_PER_MILLION_TOKENS')
    if bool(price_input) != bool(price_output):
        raise ValueError('Set both hosted usage-estimate prices or neither.')
    prices = (float(price_input), float(price_output)) if price_input and price_output else None
    budget = UsageBudget(int(os.getenv('IAM_LLM_RPM', '10')), int(os.getenv('IAM_LLM_TPM', '120000')),
                         int(os.getenv('IAM_LLM_TEST_TOKEN_BUDGET', '0')), prices=prices,
                         max_requests=int(os.getenv('IAM_LLM_MAX_REQUESTS', '200')),
                         interview_requests=int(os.getenv('IAM_LLM_MAX_INTERVIEW_REQUESTS', '60')),
                         max_output=int(os.getenv('IAM_LLM_MAX_OUTPUT_TOKENS', '2400')),
                         daily_tokens=int(os.getenv('IAM_LLM_DAILY_TOKEN_LIMIT', os.getenv('IAM_LLM_TEST_TOKEN_BUDGET', '0'))),
                         journal=os.getenv('IAM_LLM_USAGE_JOURNAL'),
                         candidate_budget_id=os.getenv('IAM_LLM_CANDIDATE_BUDGET_ID'),
                         candidate_max_requests=int(os.environ['IAM_LLM_CANDIDATE_MAX_REQUESTS']) if os.getenv('IAM_LLM_CANDIDATE_MAX_REQUESTS') else None,
                         candidate_max_units=int(os.environ['IAM_LLM_CANDIDATE_MAX_RESERVED_UNITS']) if os.getenv('IAM_LLM_CANDIDATE_MAX_RESERVED_UNITS') else None,
                         candidate_max_usd=float(os.environ['IAM_LLM_CANDIDATE_MAX_USD']) if os.getenv('IAM_LLM_CANDIDATE_MAX_USD') else None,
                         candidate_input_usd_per_million=float(os.environ['IAM_LLM_CANDIDATE_MAX_INPUT_USD_PER_MILLION']) if os.getenv('IAM_LLM_CANDIDATE_MAX_INPUT_USD_PER_MILLION') else None,
                         candidate_output_usd_per_million=float(os.environ['IAM_LLM_CANDIDATE_MAX_OUTPUT_USD_PER_MILLION']) if os.getenv('IAM_LLM_CANDIDATE_MAX_OUTPUT_USD_PER_MILLION') else None)
    if name == 'openai':
        from openai import OpenAI
        sdk = OpenAI(max_retries=0)
    else:
        from anthropic import Anthropic
        sdk = Anthropic(max_retries=0)
    provider = HostedProvider(name, model, sdk, budget)
    provider.usage_mode = usage_mode
    return provider
