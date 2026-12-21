"""Screened, bounded request lifecycle shared by the updated model clients."""
import time
import httpx
from .llm_client import LLMTransport, BACKEND, STAGE_LIMITS
from .assessment import AssessmentError
from .settings import config
from .execution_trace import emit, digest
from .model_spec import thinking_enabled,context_tokens,reasoning_tokens

def _natural_schema(profile):
    """The active turn contract contains only reply, action and broad focus."""
    from .natural_turn import NaturalTurn
    return NaturalTurn.model_json_schema()


class ConversationClient(LLMTransport):
    def __init__(self, *args, provider=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.provider = provider

    def inference_lock(self):
        from contextlib import nullcontext
        from .llm_client import _LOCK
        return _LOCK if self.provider is None else nullcontext()

    def provider_generate(self, *args, **kwargs):
        from .inference import interview_identity, inference_stage
        from hashlib import sha256
        identity = str(getattr(self, '_cache_scope', ('unbound',))[0])
        token = interview_identity.set(sha256(identity.encode()).hexdigest())
        stage_token=inference_stage.set(kwargs.pop('stage','chat_natural_turn'))
        started=time.monotonic()
        system,prompt=args[:2]
        from .inference import screen_generation_request
        try:
            screen_generation_request(system,prompt,kwargs.get('schema'),kwargs.get('tools',()),kwargs.get('history',()))
        except Exception:
            interview_identity.reset(token)
            inference_stage.reset(stage_token)
            raise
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
            inference_stage.reset(stage_token)

    def _provider_request(self, stage, system, user, schema, validator):
        import json
        from pydantic import ValidationError
        from .llm_client import schema_error
        from .privacy import require_safe_data
        emit('assessment.indicator' if stage=='fn_indicator_batch' else
             'assessment.profile' if stage=='chat_profile_match' else
             'assessment.evidence_review' if stage=='chat_evidence_review' else 'provider.stage',
             data={'stage':stage,'user':user,'schema':schema,'system':system},scoring_calls=int(stage in {'fn_indicator_batch','chat_profile_match'}))
        prompt = json.dumps(user, ensure_ascii=False, separators=(',', ':'))
        for attempt in range(2):
            if attempt:emit('recovery.attempt',data={'stage':stage},retry_attempts=1)
            self.last_metrics['generation_calls'] += 1
            result = self.provider_generate(system, prompt, schema=schema,
                max_tokens=self.hosted_output_limit(stage), deadline=min(self._deadline, time.monotonic() + self.request_timeout),
                stage=stage)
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
        # `system` is trusted, code-authored instruction text. It is not respondent
        # data and must not be sent through named-entity screening (Presidio can
        # mislabel ordinary prompt words as PERSON). Any retrieved/private material
        # interpolated into instructions is governed by source permissions instead.
        require_safe_data({'user':user,'schema':schema})
        if (self.provider is not None and self.provider.name in {'openai', 'anthropic'}
                and stage != 'chat_turn' and not self.remote_permission_for(stage)):
            emit('assessment.indicator' if stage=='fn_indicator_batch' else
                 'assessment.evidence_review' if stage=='chat_evidence_review' else
                 'assessment.profile','unavailable','source_permission',data={'stage':stage})
            raise AssessmentError('This assessment stage is not authorised for external processing.', code='source_permission')
        from .interpretation import digest
        started=time.monotonic()
        from uuid import uuid4
        request_id=str(uuid4())
        task=next((k for k in ('respondent_ids','coverage_review','requested_passages','subject_grounding','candidate_subjects',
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

    def remote_permission_for(self, stage):
        """Return the explicit per-stage external-processing decision."""
        if self.provider is None or self.provider.name not in {'openai','anthropic'}:
            return True
        permissions=getattr(self,'remote_stage_permissions',{})
        return bool(permissions.get(stage,False))

    def hosted_output_limit(self,stage):
        import os
        fallback={'chat_turn':1800,'chat_profile_match':2000,
                  'chat_evidence_review':4000}.get(stage,STAGE_LIMITS[stage])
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
        """One natural response, with one optional permission-aware lookup."""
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
        self._natural_system = (ROOT / 'prompts/fn-interviewer-v2.txt').read_text(encoding='utf-8')
        from .methodology_studio import guidance, retrieval_passages
        studio = getattr(self, 'methodology_config', None)
        self._natural_system = guidance(self._natural_system, studio, 'interviewer', request.get('profile'))
        retrieval_enabled = studio is None or studio['retrieval_enabled']
        if not retrieval_enabled:
            self._natural_system += '\nKnowledge lookup is disabled for this rehearsal. Explain the limitation rather than inventing project-specific facts.'
        from .fn_interview import methodological_guide, topic_guidance_allowed
        profile = request.get('profile')
        roadmap_key = ('citizen_' + request.get('depth', 'short')) if profile == 'citizen' else profile
        hosted_provider = self.provider is None or getattr(self.provider, 'name', '') not in {'mock'}
        roadmap_approved = (not hosted_provider or studio is None
                            or studio.get('roadmap_processing_approvals', {}).get(roadmap_key, False))
        selected_roadmaps = studio.get('roadmaps') if studio and roadmap_approved else None
        if profile:
            guide = methodological_guide(profile, request.get('depth', 'short'),
                include_topics=topic_guidance_allowed(profile,request.get('depth','short'),self.provider),
                roadmaps=selected_roadmaps)
            guide['roadmap_id'] = roadmap_key
            guide['roadmap_stage_ids'] = [stage['id'] for stage in guide['roadmap']]
            guide['roadmap_application'] = ('baseline' if studio is None else 'applied' if roadmap_approved else 'withheld')
            guide['roadmap_reason'] = None if roadmap_approved else 'hosted_processing_permission_not_confirmed'
        else:
            guide = None
        if profile is None:
            self._natural_system += ('\nDuring perspective onboarding, identify a perspective only when the participant explicitly selects or states one. '
                'Do not infer it from occupation, identity or location. If ambiguous, ask a neutral clarification. '
                'Return context_update with perspective, perspective_explicit=true and a verbatim perspective_quote from the latest participant message only for a clear selection. '
                'A city may be recorded only when explicitly named, as unverified, or as withheld when explicitly declined. '
                'Keep the reply natural and do not invent facts. The quote must exactly occur in that participant message.')
        payload = {
            'profile': profile,
            'depth': request.get('depth'),
            'language': request.get('language','en'),
            'city_or_area': request.get('scope', {}).get('city'),
            'established_scope': {key: value for key, value in request.get('scope', {}).items()
                                  if key != 'city' and value and not key.endswith('_status')},
            'current_methodological_focus': request.get('focus'),
            'guide': guide,
            'administrative_help': bool(request.get('administrative_help')),
            'conversation': deepcopy(request.get('conversation', [])),
        }
        schema = _natural_schema(profile)
        emit('prompt.build',data={'system':self._natural_system,'user':payload,'schema':schema,
             'tools':[TOOL] if retrieval_enabled else [], 'prompt_version':VERSION,'system_sha256':digest(self._natural_system)},component='conversation_client.natural_turn')
        self._natural_request = payload
        require_safe_data({'user': payload})
        validation_request = {**request, 'methodology_roadmaps': selected_roadmaps}
        validator = lambda raw: validate_turn(raw, validation_request, self.knowledge_sources)
        if self.provider is None:
            # Local vLLM preserves its structured-output and lease protocol.
            # No native tool-call extension is assumed for the pinned server.
            with self.inference_lock(), httpx.Client(trust_env=False) as http:
                return self._request(http, 'chat_turn', self._natural_system, payload,
                    schema, validator)
        prompt = json.dumps(payload, ensure_ascii=False)
        history = ()
        for round_number in range(2):
            self.last_metrics['generation_calls'] += 1
            reply = self.provider_generate(
                self._natural_system, prompt, schema=schema,
                tools=(TOOL,) if round_number == 0 and retrieval_enabled else (), history=history,
                max_tokens=self.natural_output_limit(), deadline=min(self._deadline, time.monotonic() + self.request_timeout))
            self._natural_metrics(reply)
            if not reply.tool_calls:
                return validator(reply.text)
            if not retrieval_enabled or round_number or len(reply.tool_calls) != 1:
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
                        trusted_scope={**request.get('scope',{}),'profile':profile},
                        original_question=next((row['content'] for row in reversed(payload['conversation'])
                                                if row['role']=='user'), ''),
                        **({'methodology_passages': retrieval_passages(studio)} if studio and studio['passages'] else {}))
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
