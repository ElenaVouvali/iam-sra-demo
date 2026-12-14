"""Screened, bounded request lifecycle shared by the updated model clients."""
import time
import httpx
from .llm_client import LLMTransport, BACKEND, STAGE_LIMITS
from .assessment import AssessmentError
from .settings import config
from .execution_trace import emit, digest
from .model_spec import thinking_enabled,context_tokens,reasoning_tokens

def _natural_schema(profile):
    """Constrain deterministic profile-specific output fields."""
    from .natural_turn import NaturalTurn

    schema = NaturalTurn.model_json_schema()

    if profile != 'organisational':
        schema['properties']['scope_disposition'] = {
            'type': 'null'
        }

    return schema


class ConversationClient(LLMTransport):
    def __init__(self, *args, provider=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.provider = provider

    def inference_lock(self):
        from contextlib import nullcontext
        from .llm_client import _LOCK
        return _LOCK if self.provider is None else nullcontext()

    def provider_generate(self, *args, **kwargs):
        from .inference import interview_identity
        from hashlib import sha256
        identity = str(getattr(self, '_cache_scope', ('unbound',))[0])
        token = interview_identity.set(sha256(identity.encode()).hexdigest())
        started=time.monotonic()
        system,prompt=args[:2]
        from .inference import screen_generation_request
        screen_generation_request(system,prompt,kwargs.get('schema'),kwargs.get('tools',()),kwargs.get('history',()))
        from importlib.metadata import version,PackageNotFoundError
        try:sdk_version=version(self.provider.name)
        except PackageNotFoundError:sdk_version=None
        emit('provider.request', data={'sdk_version':sdk_version,'system':system,'user':prompt,'schema':kwargs.get('schema'),
             'tools':kwargs.get('tools',()),'history':kwargs.get('history',()),'model':self.provider.model,'provider':self.provider.name,
             'output_limit':kwargs.get('max_tokens'),'system_sha256':digest(system)},model_generations=1)
        try:
            result=self.provider.generate(*args, **kwargs)
            emit('provider.response',data={'text':result.text,'tool_calls':result.tool_calls,
                 'seconds':time.monotonic()-started,'resolved_model':getattr(result,'resolved_model',None),
                 'response_id':getattr(result,'response_id',None),'input_tokens':result.input_tokens,'output_tokens':result.output_tokens},
                 provider_input_tokens=result.input_tokens,provider_output_tokens=result.output_tokens)
            return result
        except Exception as exc:
            from .exception_diagnostics import report
            report(exc,stage='provider.response',operation='ConversationClient.provider_generate',
                   provider=self.provider,seconds=time.monotonic()-started)
            raise
        finally:
            interview_identity.reset(token)

    def _provider_request(self, stage, system, user, schema, validator):
        import json
        from pydantic import ValidationError
        from .llm_client import schema_error
        from .privacy import require_safe_data
        emit('assessment.indicator' if stage=='fn_indicator_batch' else 'assessment.profile' if stage=='chat_profile_match' else 'provider.stage',
             data={'stage':stage,'user':user,'schema':schema,'system':system},scoring_calls=int(stage in {'fn_indicator_batch','chat_profile_match'}))
        prompt = json.dumps(user, ensure_ascii=False, separators=(',', ':'))
        for attempt in range(2):
            if attempt:emit('recovery.attempt',data={'stage':stage},retry_attempts=1)
            self.last_metrics['generation_calls'] += 1
            result = self.provider_generate(system, prompt, schema=schema,
                max_tokens=self.hosted_output_limit(stage), deadline=min(self._deadline, time.monotonic() + self.request_timeout))
            self.last_metrics['generated_tokens'] = self.last_metrics.get('generated_tokens', 0) + result.output_tokens
            self.last_metrics['prompt_tokens'] = self.last_metrics.get('prompt_tokens', 0) + result.input_tokens
            self.last_metrics['generation_http_seconds'] = self.last_metrics.get('generation_http_seconds', 0) + result.latency_seconds
            try:
                wire = json.loads(result.text)
                require_safe_data(wire)
                validated = validator(result.text)
            except (ValidationError, ValueError) as exc:
                from .exception_diagnostics import report
                report(exc,stage='validate',operation='ConversationClient._provider_request',provider=self.provider,
                       recovery_attempted=attempt==0)
                error = schema_error(exc)
            except AssessmentError as exc:
                from .privacy import PrivacyError
                if isinstance(exc, PrivacyError):
                    raise
                error = exc
            else:
                self.last_diagnostics.append({'stage': stage, 'attempt': attempt, 'schema_pass': True})
                if stage in {'chat_profile_match','fn_indicator_batch'}:
                    from .semantic_verification import audit_assessment
                    validated=audit_assessment(self,stage,user,validated)
                emit('assessment.indicator.result' if stage=='fn_indicator_batch' else 'assessment.profile.result' if stage=='chat_profile_match' else 'validate',data={'stage':stage,'accepted':validated})
                return validated
            self.last_diagnostics.append({'stage': stage, 'attempt': attempt, 'failure': error.code})
            system += '\nReturn a fresh response matching the schema, using only eligible IDs and exact evidence.'
        raise error

    def _start(self):
        self.last_diagnostics=[];self.last_trace=[]
        self.last_anchor_facts={};self.last_metrics={'generation_calls':0,'tokenize_calls':0,'cache_hits':0,'tokenize_cache_hits':0}
        if not hasattr(self,'session_metrics'):self.session_metrics={'generation_calls':0,'tokenize_calls':0,'latency_seconds':0.0}
        self._deadline=min(time.monotonic()+self.stage_timeout,getattr(self,'external_deadline',float('inf')))
        self.last_settings={'enable_thinking':thinking_enabled(),'backend':BACKEND,'context_tokens':context_tokens(),
            'reasoning_token_allowance':reasoning_tokens(), 'reasoning_retention':'discarded',
            'temperature':0.6 if thinking_enabled() else 0.2,'top_p':0.95 if thinking_enabled() else 0.8,'stage_deadline_seconds':self.stage_timeout,
            'request_timeout_seconds':self.request_timeout,'screened_requests':True,
            'stage_output_limits':dict(STAGE_LIMITS),'maximum_attempts_per_call':2,
            'model':config('model'),'expected_deployment':{'dtype':'half','engine':'V0','attention':'XFORMERS','tensor_parallel_size':1,'max_num_seqs':1}}

        if self.provider is not None:
            self.last_settings = {'provider': self.provider.name, 'model': self.provider.model,
                                  'screened_requests': True, 'reasoning_retention': 'discarded'}
            return

        if config('model').get('quantization'):
            self.last_settings['expected_deployment'].update(quantization=config('model')['quantization'], cpu_offload_gb=0)
        self.last_settings['expected_deployment'].update(max_model_len=context_tokens(),
            reasoning_parser='deepseek_r1' if thinking_enabled() else None)

    def bind_session(self,session_id,edit_epoch):
        scope=(session_id,edit_epoch)
        if getattr(self,'_cache_scope',None)!=scope:
            self._request_cache={};self._token_count_cache={};self._cache_scope=scope

    def _request(self,client,stage,system,user,schema,validator,retry_hint=None):
        from .privacy import require_safe_data
        require_safe_data({'system':system,'user':user,'schema':schema})
        if (self.provider is not None and self.provider.name in {'openai', 'anthropic'}
                and stage != 'chat_turn' and not getattr(self, 'remote_scoring_allowed', False)):
            emit('assessment.indicator' if stage=='fn_indicator_batch' else 'assessment.profile','unavailable','source_permission',data={'stage':stage})
            raise AssessmentError('Private assessment sources are not approved for data-sharing traffic.', code='source_permission')
        from .interpretation import digest
        started=time.monotonic()
        from uuid import uuid4
        request_id=str(uuid4())
        task=next((k for k in ('coverage_review','requested_passages','subject_grounding','candidate_subjects',
            'relevance_recheck','relevance_check','balance_check','quotations','mapping_batch','position_review') if k in user),
            'facet_evidence' if 'nominated_passages' in user else 'interpretation')
        self.last_request_context={'stage':stage,'task':task,'facet':user.get('facet'),
            'request_id':request_id,'prompt_version':getattr(self,'prompt_version',config('prompts')['version'])}
        self.last_settings['last_request_context']=dict(self.last_request_context)
        key=digest({'stage':stage,'system':system,'user':user,'schema':schema,'retry_hint':retry_hint,'endpoint':self.base_url,
            'cache_format':'validated_wire_v2',
            'model':config('model'),'request_settings':{'output_limit':STAGE_LIMITS[stage],'temperature':0.6 if thinking_enabled() else 0.2,'top_p':0.95 if thinking_enabled() else 0.8,'enable_thinking':thinking_enabled(),'context_tokens':context_tokens(),'reasoning_token_allowance':reasoning_tokens(),'backend':BACKEND},'policies':{k:config(k) for k in ['concerns','prompts']}})
        cache=getattr(self,'_request_cache',{})
        callback=getattr(self,'progress',None)
        if callback:callback(stage)
        if time.monotonic()>=self._deadline:
            raise AssessmentError("Assessment time limit reached; retry with your saved confirmation.",code="timeout")
        if key in cache:
            try: require_safe_data(cache[key])
            except AssessmentError:
                cache.clear(); self._token_count_cache={}; self._accepted_wire=None
                raise
            result=validator(cache[key])
            emit('provider.cache','skipped','validated_cache_hit',cache_hits=1)
            self.last_metrics['cache_hits']+=1
            self.last_diagnostics.append({'stage':stage,'attempt':0,'cache_hit':True,'schema_pass':True,'evidence_pass':True,'thinking_detected':False,'latency_seconds':round(time.monotonic()-started,4)})
            self.last_settings.setdefault('request_metrics',[]).append({'request_id':request_id,'stage':stage,'model_calls':0,'retries':0,'cache_hit':True,'latency_seconds':round(time.monotonic()-started,4)})
            return result
        before=self.last_metrics['generation_calls'];offset=len(self.last_diagnostics)
        trace_offset=len(self.last_trace)
        try:
            result = (self._provider_request(stage, system, user, schema, validator)
                      if self.provider is not None else
                      super()._request(client,stage,system,user,schema,validator,retry_hint=retry_hint))
            # Validators may convert passage IDs into source text or otherwise
            # transform the wire format. Cache the accepted response, not the
            # transformed model, so cache hits can run the same validator.
            if hasattr(self,'_cache_scope') and len(self.last_trace)>trace_offset:
                if len(cache)>=128:cache.pop(next(iter(cache)))
                cache[key]=self._accepted_wire
                self._accepted_wire=None
            self._accepted_wire=None
            return result
        except httpx.HTTPError as exc:
            self.last_diagnostics.append({'stage':stage,'failure':'transport','http_status':getattr(getattr(exc,'response',None),'status_code',None),'latency_seconds':round(time.monotonic()-started,4)})
            raise
        finally:
            self.session_metrics['generation_calls']+=self.last_metrics['generation_calls']-before
            self.session_metrics['tokenize_calls']+=self.last_metrics['tokenize_calls']
            self.session_metrics['latency_seconds']+=time.monotonic()-started
            self.last_settings.setdefault('request_metrics',[]).append({'request_id':request_id,'stage':stage,'model_calls':self.last_metrics['generation_calls']-before,
                'retries':sum(d.get('attempt',0)>0 for d in self.last_diagnostics[offset:]),'cache_hit':False,'latency_seconds':round(time.monotonic()-started,4)})

    def hosted_output_limit(self,stage):
        import os
        fallback={'chat_turn':2400,'chat_profile_match':2000}.get(stage,STAGE_LIMITS[stage])
        cap=getattr(getattr(self.provider,'budget',None),'max_output',STAGE_LIMITS[stage])
        value=int(os.getenv('IAM_HOSTED_'+stage.upper()+'_MAX_OUTPUT',str(min(fallback,cap))))
        if not 200<=value<=8192 or value>cap:
            raise AssessmentError('Invalid hosted output allowance.',code='budget')
        return value

    def natural_output_limit(self):
        import os
        if self.provider is None:return STAGE_LIMITS['chat_turn']
        if os.getenv('IAM_HOSTED_TURN_MAX_OUTPUT'):
            return int(os.environ['IAM_HOSTED_TURN_MAX_OUTPUT'])
        return self.hosted_output_limit('chat_turn')

    def natural_turn(self, request, collection=None):
        """One natural generation with optional bounded knowledge continuation."""
        from copy import deepcopy
        import json
        from .knowledge_tool import TOOL, search_tool, Search
        from .natural_turn import NaturalTurn, VERSION, validate_turn
        from .settings import ROOT
        from .privacy import require_safe_data
        self.prompt_version = VERSION
        self._start()
        self.knowledge_sources = {}
        self.last_metrics['retrieval_calls'] = 0
        self._natural_collection = collection
        # The full source collection never becomes a prompt field.
        self._natural_system = (ROOT / 'prompts/fn-interviewer-v2.txt').read_text()
        payload = deepcopy(request)
        payload.pop('validation_context', None)
        payload.pop('retrieved_context', None)
        payload.pop('indicator_ids', None)
        payload.pop('priority_context', None)
        payload['information_history'] = request.get('information_history', [])
        if (getattr(self.provider, 'name', '') in {'openai', 'anthropic'}
                or getattr(self.provider, 'usage_mode', '') == 'complimentary_synthetic'):
            # Controller-authored reference questions and source explanations
            # may contain private FN excerpts. Share only source-free model text
            # and fictional participant answers, plus authored goal metadata.
            if not request.get('last_question_model_generated'):
                payload['last_question'] = request['fn'].get('purpose', '')
            pending=payload.get('pending_question')
            if pending and not pending.get('model_generated'):
                pending['text']=request['fn'].get('purpose','Please clarify the current administrative choice.')
                pending['text_status']='purpose_only_exact_wording_not_cleared'
            payload['recent_dialogue'] = [row for row in payload.get('recent_dialogue', [])
                                          if row.get('role') == 'respondent' or row.get('model_generated')]
            payload['answered_questions'] = []
            payload['previous_questions'] = []
            payload['information_history'] = [row for row in payload['information_history'] if row.get('model_generated')]
        emit('prompt.build',data={'system':self._natural_system,'user':payload,'schema':_natural_schema(request.get('profile')),
             'tools':[TOOL], 'prompt_version':VERSION,'system_sha256':digest(self._natural_system)},component='conversation_client.natural_turn')
        self._natural_request = payload
        require_safe_data({'user': payload})
        if self.provider is None:
            # Local vLLM preserves its structured-output and lease protocol.
            # No native tool-call extension is assumed for the pinned server.
            with self.inference_lock(), httpx.Client(trust_env=False) as http:
                return self._request(http, 'chat_turn', self._natural_system, payload,
                    _natural_schema(request.get('profile')), lambda raw: validate_turn(raw, request, {}))
        prompt = json.dumps(payload, ensure_ascii=False)
        history = ()
        for round_number in range(2):
            self.last_metrics['generation_calls'] += 1
            reply = self.provider_generate(
                self._natural_system, prompt, schema=_natural_schema(request.get('profile')),
                tools=(TOOL,) if round_number == 0 else (), history=history,
                max_tokens=self.natural_output_limit(), deadline=min(self._deadline, time.monotonic() + self.request_timeout))
            self._natural_metrics(reply)
            if not reply.tool_calls:
                return validate_turn(reply.text, request, self.knowledge_sources)
            if round_number or len(reply.tool_calls) != 1:
                raise AssessmentError('Only one knowledge lookup is permitted per turn.', code='budget')
            call = reply.tool_calls[0]
            if call['name'] != TOOL['name']:
                raise AssessmentError('Unknown tool request.', code='schema')
            from pydantic import ValidationError
            try:
                Search.model_validate(call['arguments'])
            except ValidationError:
                result={'status':'invalid_arguments','passages':[]}
            else:
                try:
                    result = search_tool(collection, call['arguments'],
                        remote=self.provider.name in {'openai', 'anthropic'},
                        shared=getattr(self.provider, 'usage_mode', '') == 'complimentary_synthetic',
                        trusted_scope={**request.get('context',{}),'profile':request.get('profile')}, original_question=request['answer'])
                except (ValueError,TypeError,OSError):
                    result={'status':'unavailable','passages':[]}

            emit('retrieval.result','unavailable' if result['status']=='unavailable' else 'failed' if result['status']=='invalid_arguments' else 'passed',result['status'],data={'arguments':call['arguments'],'result':result},retrievals=1)
            self.last_metrics['retrieval_calls'] += 1
            self.knowledge_sources = {p['id']: p for p in result['passages']}
            wire_result = json.dumps(result, ensure_ascii=False)
            if self.provider.name == 'anthropic':
                history = ({'role': 'user', 'content': prompt},
                           {'role': 'assistant', 'content': list(reply.continuation)},
                           {'role': 'user', 'content': [
                               {'type': 'tool_result', 'tool_use_id': call['id'], 'content': wire_result}]})
            else:
                history = ({'role': 'user', 'content': prompt}, *reply.continuation,
                           {'type': 'function_call_output', 'call_id': call['id'], 'output': wire_result})
        raise AssessmentError('Knowledge lookup limit reached.', code='budget')

    def _natural_metrics(self, result):
        self.last_metrics['generated_tokens'] = self.last_metrics.get('generated_tokens', 0) + result.output_tokens
        self.last_metrics['prompt_tokens'] = self.last_metrics.get('prompt_tokens', 0) + result.input_tokens
        self.last_metrics['generation_http_seconds'] = self.last_metrics.get('generation_http_seconds', 0) + result.latency_seconds

    def repair_natural_turn(self, request, turn, reason):
        """Repair only the transition, without interpreting the original answer again."""
        from .natural_turn import NaturalTurn, validate_turn
        from .privacy import require_safe_data
        import json
        prompt = {**self._natural_request, 'fn': request['fn'], 'previous_reply': turn['reply'],
                  'rejected_transition': reason,
                  'instruction': ('Repair only the reply/action/eligible target. Keep the substantive explanation when '
                                  'appropriate, and annotate every explanation still present in the revised '
                                  'visible reply with a valid source ID and exact original request span. '
                                  'Do not invent new respondent evidence, source IDs or local facts. '
                                  'Choose an eligible next objective, or respond without advancing.')}
        require_safe_data({'user': prompt})
        if self.provider is None:
            with self.inference_lock(), httpx.Client(trust_env=False) as http:
                repaired = self._request(http, 'chat_turn', self._natural_system, prompt,
                    _natural_schema(request.get('profile')), lambda raw: validate_turn(raw, request, self.knowledge_sources))
        else:
            self.last_metrics['generation_calls'] += 1
            result = self.provider_generate(self._natural_system, json.dumps(prompt),
                schema=_natural_schema(request.get('profile')), max_tokens=self.natural_output_limit(), deadline=min(self._deadline, time.monotonic() + self.request_timeout))
            if result.tool_calls:
                raise AssessmentError('No tool is permitted during transition repair.', code='schema')
            self._natural_metrics(result)
            repaired = validate_turn(result.text, request, self.knowledge_sources)
        # Evidence has already committed. A repair cannot revise or add it.
        repaired['coverage'] = []
        repaired['topics'] = []
        repaired['priorities'] = None
        repaired['context_facts'] = []
        repaired['scope_disposition'] = None
        # All new exposures already passed validate_turn. If repair retained an
        # original explanation verbatim but omitted its annotation, carry over
        # only that previously validated exposure. Never retain an explanation
        # that is absent from the accepted visible reply.
        exposures = list(repaired['information_exposures'])
        for original in turn.get('information_exposures', []):
            if original['text'] not in repaired['reply']:
                continue
            if any(sid not in self.knowledge_sources for sid in original['source_ids']):
                continue
            if original not in exposures and len(exposures) < 3:
                exposures.append(original)
        repaired['information_exposures'] = exposures
        return repaired
