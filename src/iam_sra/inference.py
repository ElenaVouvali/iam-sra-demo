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
interview_allocation = ContextVar('interview_allocation', default='public')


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
    """Durable rolling and optional financially bounded hosted inference."""
    ASSESSMENT_STAGES={'chat_evidence_review','chat_profile_match','fn_indicator_batch'}

    def __init__(self, rpm, tpm, total, prices=None, *, max_requests=200, interview_requests=60,
                 max_output=2400, daily_tokens=None, journal=None, financial_budget_usd=None,
                 financial_baseline_usd=None, input_price_per_million=None, output_price_per_million=None,
                 assessment_reserve_usd=0, allocation='public', interview_budget_usd=None,
                 interview_assessment_reserve_usd=0, recovery_budget_usd=None,
                 recovery_assessment_reserve_usd=0, recovery_interview_budget_usd=None,
                 recovery_interview_assessment_reserve_usd=0):
        if min(rpm, tpm) <= 0 or (total is not None and total <= 0):
            raise ValueError('Hosted inference needs positive request and token limits.')
        if prices and any(not math.isfinite(price) or price < 0 for price in prices):
            raise ValueError('Hosted cost estimates need finite nonnegative prices.')
        if ((max_requests is not None and max_requests <= 0) or
            (interview_requests is not None and interview_requests <= 0) or max_output <= 0 or
            (daily_tokens is not None and daily_tokens <= 0)):
            raise ValueError('All hosted limits must be positive.')
        self.max_requests, self.interview_requests, self.max_output = max_requests, interview_requests, max_output
        self.daily_tokens, self.journal = daily_tokens, journal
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
                db.execute('CREATE TABLE IF NOT EXISTS rolling_reservations (reserved_at REAL NOT NULL, interview TEXT NOT NULL, units INTEGER NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS financial_reservations (id INTEGER PRIMARY KEY, allocation TEXT NOT NULL, interview TEXT NOT NULL, stage TEXT NOT NULL, reserved_usd REAL NOT NULL, actual_usd REAL, input_tokens INTEGER, output_tokens INTEGER, reserved_at REAL NOT NULL, status TEXT NOT NULL)')
        self.prices = prices
        self.rpm, self.tpm, self.total = rpm, tpm, total
        self.financial_budget_usd=financial_budget_usd
        self.financial_baseline_usd=financial_baseline_usd
        self.input_price_per_million=input_price_per_million
        self.output_price_per_million=output_price_per_million
        self.assessment_reserve_usd=float(assessment_reserve_usd)
        self.allocation=allocation
        self.interview_budget_usd=interview_budget_usd
        self.interview_assessment_reserve_usd=float(interview_assessment_reserve_usd)
        self.recovery_budget_usd=recovery_budget_usd
        self.recovery_assessment_reserve_usd=float(recovery_assessment_reserve_usd)
        self.recovery_interview_budget_usd=recovery_interview_budget_usd
        self.recovery_interview_assessment_reserve_usd=float(recovery_interview_assessment_reserve_usd)
        self.financial_mode=financial_budget_usd is not None
        if self.financial_mode:
            vals=(financial_budget_usd,financial_baseline_usd,input_price_per_million,output_price_per_million,self.assessment_reserve_usd,
                  interview_budget_usd,self.interview_assessment_reserve_usd)
            if not journal or any(value is None or not math.isfinite(float(value)) or float(value)<0 for value in vals):
                raise ValueError('Financial budget, historical baseline, current prices and durable journal must be explicit.')
            if (float(input_price_per_million)<=0 or float(output_price_per_million)<=0 or
                not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}',allocation) or
                float(interview_budget_usd)<=0 or self.assessment_reserve_usd<=0 or
                self.interview_assessment_reserve_usd<=0):
                raise ValueError('Invalid financial allocation or model pricing.')
            if self.assessment_reserve_usd>float(financial_budget_usd):
                raise ValueError('Assessment reserve exceeds the approved financial allocation.')
            if self.interview_assessment_reserve_usd>float(interview_budget_usd):
                raise ValueError('Per-interview assessment reserve exceeds its allocation.')
        if recovery_budget_usd is not None:
            recovery_values=(recovery_budget_usd,recovery_interview_budget_usd,
                self.recovery_assessment_reserve_usd,self.recovery_interview_assessment_reserve_usd)
            if (not self.journal or not prices or
                    any(value is None or not math.isfinite(float(value)) or float(value)<0 for value in recovery_values) or
                    float(recovery_budget_usd)<=0 or float(recovery_interview_budget_usd)<=0 or
                    self.recovery_assessment_reserve_usd<=0 or self.recovery_interview_assessment_reserve_usd<=0 or
                    float(input_price_per_million or 0)<=0 or float(output_price_per_million or 0)<=0 or
                    self.recovery_assessment_reserve_usd>float(recovery_budget_usd) or
                    self.recovery_interview_assessment_reserve_usd>float(recovery_interview_budget_usd)):
                raise ValueError('Recovery budgets require explicit prices, durable accounting and assessment reserves.')
        self.window = deque()
        self.reserved = 0
        self.input_tokens = self.output_tokens = self.calls = 0
        self.lock = Lock()

    def reserve(self, amount, *, max_output=0, stage='conversation'):
        now = time.monotonic()
        with self.lock:
            identity = interview_identity.get()
            recovery_finance=(interview_allocation.get()=='recovery' and self.recovery_budget_usd is not None)
            financial_mode=self.financial_mode or recovery_finance
            allocation='recovery' if recovery_finance else self.allocation
            financial_budget=self.recovery_budget_usd if recovery_finance else self.financial_budget_usd
            assessment_reserve=self.recovery_assessment_reserve_usd if recovery_finance else self.assessment_reserve_usd
            interview_budget=self.recovery_interview_budget_usd if recovery_finance else self.interview_budget_usd
            interview_assessment_reserve=(self.recovery_interview_assessment_reserve_usd if recovery_finance
                                          else self.interview_assessment_reserve_usd)
            day = time.strftime('%Y-%m-%d', time.gmtime())
            if day != self.day:
                self.day, self.day_tokens = day, 0
            if not financial_mode and (
                (self.max_requests is not None and self.calls >= self.max_requests) or
                (self.interview_requests is not None and self.interview_calls.get(identity, 0) >= self.interview_requests) or
                (self.daily_tokens is not None and self.day_tokens + amount > self.daily_tokens)):
                raise AssessmentError('Hosted usage ceiling reached.', code='budget')
            while self.window and now - self.window[0][0] >= 60:
                self.window.popleft()
            if not financial_mode and self.total is not None and self.reserved + amount > self.total:
                raise AssessmentError('Hosted test token budget reached.', code='budget')
            reservation_id=None
            if self.journal:
                import sqlite3
                with sqlite3.connect(self.journal, timeout=5) as db:
                    db.execute('BEGIN IMMEDIATE')
                    total, requests = db.execute('SELECT COALESCE(SUM(tokens),0), COUNT(*) FROM reservations').fetchone()
                    rolling_count,rolling_units=db.execute('SELECT COUNT(*),COALESCE(SUM(units),0) FROM rolling_reservations WHERE reserved_at>?',(time.time()-60,)).fetchone()
                    if rolling_count>=self.rpm or rolling_units+amount>self.tpm:
                        raise AssessmentError('Hosted request limit reached. Try again shortly.',code='service_busy')
                    used = db.execute('SELECT COALESCE(SUM(tokens),0) FROM reservations WHERE day=?', (day,)).fetchone()[0]
                    count = db.execute('SELECT COUNT(*) FROM reservations WHERE interview=?', (identity,)).fetchone()[0]
                    if not financial_mode and ((self.total is not None and total + amount > self.total) or
                        (self.max_requests is not None and requests >= self.max_requests) or
                        (self.interview_requests is not None and count >= self.interview_requests) or
                        (self.daily_tokens is not None and used + amount > self.daily_tokens)):
                        raise AssessmentError('Durable hosted usage ceiling reached.', code='budget')
                    if not recovery_finance:
                        db.execute('INSERT INTO reservations VALUES (?,?,?)', (day, identity, amount))
                    db.execute('INSERT INTO rolling_reservations VALUES (?,?,?)',(time.time(),identity,amount))
                    if financial_mode:
                        input_units=max(0,amount-max_output)
                        # The application reserves UTF-8 bytes as a conservative
                        # input-token upper bound. Apply the documented long
                        # context surcharge whenever that upper bound crosses
                        # the model threshold; the output cap is reserved in
                        # full, including for retries and failed requests.
                        if input_units > 272_000:
                            cost=(input_units*2*float(self.input_price_per_million)
                                  +max_output*1.5*float(self.output_price_per_million))/1_000_000
                        else:
                            cost=(input_units*float(self.input_price_per_million)
                                  +max_output*float(self.output_price_per_million))/1_000_000
                        spent=db.execute('SELECT COALESCE(SUM(COALESCE(actual_usd,reserved_usd)),0) FROM financial_reservations WHERE allocation=?',(allocation,)).fetchone()[0]
                        interview_spent=db.execute('SELECT COALESCE(SUM(COALESCE(actual_usd,reserved_usd)),0) FROM financial_reservations WHERE allocation=? AND interview=?',(allocation,identity)).fetchone()[0]
                        cap=float(financial_budget)
                        ordinary_cap=cap-(0 if stage in self.ASSESSMENT_STAGES else assessment_reserve)
                        interview_cap=float(interview_budget)-(0 if stage in self.ASSESSMENT_STAGES else interview_assessment_reserve)
                        baseline=0 if recovery_finance else float(self.financial_baseline_usd)
                        if baseline+spent+cost>ordinary_cap:
                            raise AssessmentError('Approved inference funds are reserved for assessment or exhausted.',code='budget')
                        if interview_spent+cost>interview_cap:
                            raise AssessmentError('This interview has reached its approved financial allocation.',code='budget')
                        cursor=db.execute('INSERT INTO financial_reservations (allocation,interview,stage,reserved_usd,reserved_at,status) VALUES (?,?,?,?,?,?)',
                            (allocation,identity,stage,cost,time.time(),'reserved'))
                        reservation_id=cursor.lastrowid
            if not recovery_finance:
                self.interview_calls[identity] = self.interview_calls.get(identity, 0) + 1
                self.day_tokens += amount
                self.reserved += amount
            if not self.journal and (len(self.window)>=self.rpm or sum(n for _,n in self.window)+amount>self.tpm):
                raise AssessmentError('Hosted request limit reached. Try again shortly.',code='service_busy')
            self.window.append((now, amount))
            if not recovery_finance:self.calls += 1
            return reservation_id

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            recent = [amount for started, amount in self.window if now-started < 60]
            actual_usd=reserved_usd=recovery_actual=recovery_reserved=None
            if self.financial_mode and self.journal:
                import sqlite3
                with sqlite3.connect(self.journal,timeout=5) as db:
                    actual_usd,reserved_usd=db.execute('SELECT COALESCE(SUM(actual_usd),0),COALESCE(SUM(COALESCE(actual_usd,reserved_usd)),0) FROM financial_reservations WHERE allocation=?',(self.allocation,)).fetchone()
            if self.recovery_budget_usd is not None and self.journal:
                import sqlite3
                with sqlite3.connect(self.journal,timeout=5) as db:
                    recovery_actual,recovery_reserved=db.execute("SELECT COALESCE(SUM(actual_usd),0),COALESCE(SUM(COALESCE(actual_usd,reserved_usd)),0) FROM financial_reservations WHERE allocation='recovery'").fetchone()
            return {'attempted_calls': self.calls, 'reserved_test_tokens': self.reserved,
                    'provider_input_tokens': self.input_tokens, 'provider_output_tokens': self.output_tokens,
                    'test_token_limit': self.total,
                    'attempts_last_minute': len(recent), 'reserved_tokens_last_minute': sum(recent),
                    'requests_per_minute_limit': self.rpm, 'tokens_per_minute_limit': self.tpm,
                    'financial_allocation':self.allocation if self.financial_mode else None,
                    'financial_budget_usd':self.financial_budget_usd,
                    'financial_baseline_usd':self.financial_baseline_usd,
                    'reserved_or_actual_usd':reserved_usd,'settled_actual_usd':actual_usd,
                    'assessment_reserve_usd':self.assessment_reserve_usd if self.financial_mode else None,
                    'interview_budget_usd':self.interview_budget_usd,
                    'interview_assessment_reserve_usd':self.interview_assessment_reserve_usd if self.financial_mode else None,
                    'recovery_budget_usd':self.recovery_budget_usd,
                    'recovery_assessment_reserve_usd':self.recovery_assessment_reserve_usd if self.recovery_budget_usd is not None else None,
                    'recovery_reserved_or_actual_usd':recovery_reserved,
                    'recovery_settled_actual_usd':recovery_actual,
                    'estimated_usage_usd': (sum(t*p for t,p in zip(
                        (self.input_tokens, self.output_tokens), self.prices))/1_000_000 if self.prices else None)}

    def record(self, generation, reservation_id=None):
        with self.lock:
            self.input_tokens += generation.input_tokens
            self.output_tokens += generation.output_tokens
            if reservation_id is not None and self.journal:
                import sqlite3
                actual=(generation.input_tokens*float(self.input_price_per_million)+
                        generation.output_tokens*float(self.output_price_per_million))/1_000_000
                with sqlite3.connect(self.journal,timeout=5) as db:
                    db.execute('UPDATE financial_reservations SET actual_usd=?,input_tokens=?,output_tokens=?,status=? WHERE id=?',
                               (actual,generation.input_tokens,generation.output_tokens,'settled',reservation_id))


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

    def generate(self, system, prompt, *, schema=None, tools=(), max_tokens, deadline, history=(), _stage='chat_natural_turn'):
        if not 1 <= max_tokens <= self.budget.max_output:
            raise AssessmentError('Output allowance exceeds the configured limit.', code='budget')
        screen_generation_request(system, prompt, schema, tools, history)
        structure = strict_schema(schema) if schema is not None else None
        # Reserve conservatively by UTF-8 bytes plus the output allowance. Usage
        # returned by the SDK is measured separately for evaluation.
        amount = len(json.dumps([system, prompt, structure, tools, history], ensure_ascii=False).encode()) + max_tokens
        started = time.monotonic()
        for attempt in range(2):
            check_cancellation(deadline)
            remaining = deadline - time.monotonic()
            reservation_id=self.budget.reserve(amount,max_output=max_tokens,stage=_stage)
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
            self.budget.record(generation,reservation_id)
            emit('provider.http_response',data={'attempt':attempt,'seconds':time.monotonic()-started})
            require_safe_data({'text': generation.text, 'tool_calls': list(generation.tool_calls)})
            check_cancellation(deadline)
            return Generation(generation.text, generation.input_tokens, generation.output_tokens,
                              generation.tool_calls, time.monotonic() - started, generation.continuation,generation.resolved_model,generation.response_id)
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
            reply = client.responses.create(model=self.model, instructions=system, input=list(history) if history else prompt,
                                            max_output_tokens=maximum, store=False, **options)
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
                              getattr(usage, 'output_tokens', 0), calls, continuation=continuation,resolved_model=getattr(reply,'model',None),response_id=getattr(reply,'id',None))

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
    financial=os.getenv('IAM_LLM_FINANCIAL_BUDGET_USD')
    def optional_count(name,default):
        value=os.getenv(name,str(default))
        return None if value in {'0','disabled','unlimited'} else int(value)
    budget = UsageBudget(int(os.getenv('IAM_LLM_RPM', '10')), int(os.getenv('IAM_LLM_TPM', '120000')),
                         None if financial else int(os.getenv('IAM_LLM_TEST_TOKEN_BUDGET', '0')), prices=prices,
                         max_requests=optional_count('IAM_LLM_MAX_REQUESTS',200),
                         interview_requests=optional_count('IAM_LLM_MAX_INTERVIEW_REQUESTS',60),
                         max_output=int(os.getenv('IAM_LLM_MAX_OUTPUT_TOKENS', '2400')),
                         daily_tokens=None if financial else int(os.getenv('IAM_LLM_DAILY_TOKEN_LIMIT', os.getenv('IAM_LLM_TEST_TOKEN_BUDGET', '0'))),
                         journal=os.getenv('IAM_LLM_USAGE_JOURNAL'),
                         financial_budget_usd=float(financial) if financial else None,
                         financial_baseline_usd=float(os.getenv('IAM_LLM_FINANCIAL_BASELINE_USD','')) if financial else None,
                         # Recovery-only financial allocations also need the
                         # configured prices, while the ordinary public
                         # allocation may remain on its existing request caps.
                         input_price_per_million=float(price_input) if price_input else None,
                         output_price_per_million=float(price_output) if price_output else None,
                         assessment_reserve_usd=float(os.getenv('IAM_LLM_ASSESSMENT_RESERVE_USD','0')),
                         allocation=os.getenv('IAM_LLM_ALLOCATION','public'),
                         interview_budget_usd=float(os.getenv('IAM_LLM_INTERVIEW_FINANCIAL_BUDGET_USD','')) if os.getenv('IAM_LLM_INTERVIEW_FINANCIAL_BUDGET_USD') else None,
                         interview_assessment_reserve_usd=float(os.getenv('IAM_LLM_INTERVIEW_ASSESSMENT_RESERVE_USD','0')),
                         recovery_budget_usd=float(os.getenv('IAM_LLM_RECOVERY_BUDGET_USD','')) if os.getenv('IAM_LLM_RECOVERY_BUDGET_USD') else None,
                         recovery_assessment_reserve_usd=float(os.getenv('IAM_LLM_RECOVERY_ASSESSMENT_RESERVE_USD','0')),
                         recovery_interview_budget_usd=float(os.getenv('IAM_LLM_RECOVERY_INTERVIEW_BUDGET_USD','')) if os.getenv('IAM_LLM_RECOVERY_INTERVIEW_BUDGET_USD') else None,
                         recovery_interview_assessment_reserve_usd=float(os.getenv('IAM_LLM_RECOVERY_INTERVIEW_ASSESSMENT_RESERVE_USD','0')))
    if name == 'openai':
        from openai import OpenAI
        sdk = OpenAI(max_retries=0)
    else:
        from anthropic import Anthropic
        sdk = Anthropic(max_retries=0)
    provider = HostedProvider(name, model, sdk, budget)
    provider.usage_mode = usage_mode
    return provider
