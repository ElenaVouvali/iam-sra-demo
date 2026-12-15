"""A thin operation/presentation adapter over the existing conversation engine."""
from copy import deepcopy
from pathlib import Path, PurePath
from hashlib import sha256
import json
import logging
import os
import re
import subprocess
import threading
from .errors import APIError
from .schemas import API_VERSION, SessionView
from ..assessment import AssessmentError
from ..conversation_session import ConversationSession
from .session_kind import chat_session
from ..privacy import NOTICE, PrivacyError, detector, require_clean, require_safe_data, screened_export
from ..settings import config, ROOT

_log = logging.getLogger(__name__)

CLAIM_FIELDS = ('evidence_id', 'event_id', 'dimension', 'kind', 'interpretation',
                'span_quote', 'subject', 'temporality', 'domain', 'information_context',
                'independent_prior_knowledge', 'external_verification', 'status',
                'confirmation_status', 'topic_ids', 'outcome_relation', 'evidence_basis')


def fields(value, names):
    return {key: deepcopy(value[key]) for key in names if key in value}


def source(value):
    value = value or {}
    result = fields(value, ('document', 'document_title', 'locator', 'location', 'sha256', 'source_status'))
    for name in ('document', 'document_title'):
        if name in result:
            result[name] = PurePath(result[name]).name
    return result


def question(value):
    if not value:
        return None
    return fields(value, ('id', 'question_text', 'format', 'dimension', 'stage',
                          'elicitation_context', 'information_context', 'topic_ids'))


def scenario(value):
    if not value:
        return None
    return {**fields(value, ('id', 'title', 'text', 'unknowns', 'version', 'city','scenario_bank_version',
                            'source_status','source_verification','source_refs','illustrative_assumptions')),
            'source': source(value.get('source')), 'illustrative': True}


def information(value):
    content = value.get('content') or {}
    passages = {row['id']: row for row in content.get('passages', []) if 'id' in row}
    result = fields(value, ('id', 'kind', 'acknowledged', 'text', 'version', 'sequence',
                            'source_ids', 'displayed_at', 'acknowledged_at'))
    result['content'] = {**fields(content, ('status', 'label', 'notice', 'corpus_version')),
                         'excerpts': [{**fields(row, ('quotation', 'passage_id')),
                                       'source': source(row.get('source') or passages.get(row.get('passage_id'), {}).get('source')
                                                        or passages.get(row.get('passage_id'), {}))}
                                      for row in content.get('excerpts', [])]}
    return result


def estimate(value):
    if not value:
        return None
    result = fields(value, ('crl', 'explanation', 'uncertainty', 'status', 'validation_status',
                            'evidence_ids', 'approved_by', 'numerical_srl', 'assessment_scope_version'))
    result['source'] = source(value.get('source'))
    result['criteria'] = [{**fields(row, ('level', 'status', 'reason', 'evidence_ids')),
                           'supporting_evidence': [fields(c, CLAIM_FIELDS) for c in row.get('supporting_evidence', [])]}
                          for row in value.get('criteria', [])]
    return result


class ControllerAdapter:
    def __init__(self, engine_factory=None, clients_factory=None, readiness=None, provider=None):
        self.engine_factory = engine_factory or ConversationSession
        self.clients_factory = clients_factory
        self.provider = provider
        self.readiness_override = readiness
        self.fixture = engine_factory is not None
        self._collection = None
        self._source_signature = None
        self._corpus_lock = threading.Lock()

    def _signature(self, collection):
        from ..conversation_corpus import corpus_path
        paths = [corpus_path(),ROOT/'src/iam_sra/scenario_expansion.py',ROOT/'references/source-register.json',
                 *sorted((ROOT/'configs').glob('*.json')),
                 ROOT/'src/iam_sra/conversation_sources.py',
                 *(ROOT/row['path'] for row in collection['sources'])]
        # Legacy sessions still use their original source requirements. Chat creation
        # separately requires all registered interview PDFs and derived anchors.
        paths += [p for p in [ROOT/'references/chat-source-register.json',
            ROOT/'references/private/chat-rubrics-v1.json',
            *sorted((ROOT/'references/private').glob('SRAA*.pdf'))] if p.is_file()]
        return tuple(sha256(path.read_bytes()).hexdigest() for path in paths)

    def readiness(self):
        if self.readiness_override:
            return self.readiness_override()
        try:
            detector()
        except PrivacyError:
            raise APIError('privacy_unavailable', 503) from None
        from ..conversation_corpus import load_corpus
        try:
            with self._corpus_lock:
                if self._collection is None or self._signature(self._collection) != self._source_signature:
                    self._collection = None
                    collection = load_corpus()
                    self._source_signature = self._signature(collection)
                    self._collection = collection
        except PrivacyError as exc:
            raise APIError(exc.code, 503) from None
        except (ValueError, OSError, KeyError, AssessmentError, subprocess.SubprocessError):
            raise APIError('source_unavailable', 503) from None
        return {'privacy': 'ready', 'corpus': 'ready'}

    def create(self):
        self.readiness()
        try:
            return self.engine_factory() if self.fixture else ConversationSession(collection=self._collection)
        except PrivacyError as exc:
            raise APIError(exc.code, 503) from None
        except (ValueError, OSError, KeyError):
            raise APIError('source_unavailable', 503) from None

    def create_chat(self, depth='short', assisted=False, session_id=None):
        """Create the FN chatbot directly, without constructing legacy assessment state."""
        self.readiness()
        try:
            from ..chat_session import ChatSession
            from ..readiness_bank import load_bank
            if self.fixture:
                # Fixtures may provide a synthetic bank/corpus through the old
                # session factory; production chat never constructs that engine.
                fixture_engine = self.engine_factory()
                bank_owner = getattr(fixture_engine, 'indicators', None)
                bank = bank_owner.bank if bank_owner is not None else load_bank()
                corpus = getattr(fixture_engine, 'collection', self._collection)
            else:
                bank, corpus = load_bank(), self._collection
            chat = ChatSession(bank, depth, self.fixture or os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL') == '1',
                               assisted, corpus, session_id=session_id)
            chat.architecture_v2 = (self.provider is not None or bool(os.getenv('IAM_SRA_SESSION_DB'))
                                    or os.getenv('IAM_SRA_ARCHITECTURE_V2') == '1')
            if chat.architecture_v2:
                chat.fn.strategy = 'model_led_fn'
                chat.inference_configuration = {**(chat.inference_configuration if self.provider is None else {}),
                                                'fn_interview_strategy': chat.fn.strategy,
                                                'interviewer_prompt': 'fn-natural-turn-3.0.0'}
                if self.provider is not None:
                    chat.model_provenance = {'provider': self.provider.name, 'model': self.provider.model,
                                             'usage_mode': getattr(self.provider, 'usage_mode', 'synthetic_private')}
                elif os.getenv('IAM_LOCAL_MODEL'):
                    chat.inference_configuration['model_alias'] = os.environ['IAM_LOCAL_MODEL']
            if self.provider is not None and getattr(self.provider, 'usage_mode', '') != 'approved_research':
                banner = ('This is a fictional rehearsal. Use synthetic answers only. '
                          'Screened synthetic replies are processed by an external model service.' if
                          self.provider.name in {'openai', 'anthropic'} else
                          'This is an offline rehearsal with simulated model responses. Use fictional answers only.')
                chat.messages[0]['text'] += '\n\n' + banner
            return chat
        except PrivacyError as exc:
            raise APIError(exc.code, 503) from None
        except (ValueError, OSError, KeyError, AssessmentError):
            raise APIError('source_unavailable', 503) from None

    def onboarding(self):
        baseline = config('baseline')
        return {name: deepcopy(baseline[name]) for name in ('perspectives', 'stakeholders', 'cities', 'familiarity')}

    def allowed(self, engine):
        chat = chat_session(engine)
        if chat is not None:
            if getattr(chat,'recovery_pending_resume',False):
                return ['chat_resume']
            result=['reset'] + (['chat_message'] if chat.stage != 'ended' else [])
            if chat.messages:
                result.append('chat_question_feedback')
            if (chat.stage == 'ended' and chat.participant_review
                    and chat.reviewer_feedback is None):
                result += ['chat_feedback']
            return result
        result = ['reset']
        state = engine.state
        if state in {'general_welcome', 'general_context'}:
            return result + ['set_context'] + (['start_assessment'] if engine.indicator_view().get('available') else [])
        result += ['back', 'edit_context'] if not getattr(engine,'assessment_route',False) else []
        if any(e['active'] and e['confirmed'] for p in (engine.general, engine.scenario) if p for e in p.events):
            result.append('edit_answer')
        if state.endswith('_interview'):
            result += ['answer', 'finish']
        if state in {'general_review', 'scenario_review'}:
            result += ['confirm_answer', 'correct_interpretation']
        if state == 'general_baseline_review':
            result.append('confirm_general')
        if state == 'offer':
            result += ['select_scenario', 'accept_scenario', 'decline_scenario']
        if state in {'scenario_baseline_review', 'final_review'}:
            result.append('confirm_final')
        if engine.stage == 'scenario' and not engine.pending:
            exposures = engine.information_exposures
            if sum(e['kind'] == 'explanation' for e in exposures) < engine.instrument['information_budget']:
                result.append('ask_information')
            if any(not e['acknowledged'] for e in exposures):
                result.append('acknowledge')
            active = [e for e in engine.scenario.events if e['active']]
            if (any(e['kind'] == 'explanation' for e in exposures)
                    and not any(e['question']['id'] == 'scenario_reflection' for e in active)
                    and len(active) < engine.scenario.maximum_questions
                    and any(q['question_id'] == 'scenario_reflection' and q['stage'] == 'scenario'
                            and q['variant_id'] == ('organisation' if engine.respondent['perspective'] == 'organisation' else 'personal')
                            for q in engine.collection['questions'])):
                result.append('start_reflection')
        if state == 'final' and engine.respondent['perspective'] == 'personal' and os.getenv('IAM_DEVELOPER') == '1' and not getattr(engine,'assessment_route',False) and not (engine.indicators and engine.indicators.current):
            result.append('provisional_estimate')
        if state == 'final':
            view = engine.indicator_view()
            if view.get('available'):
                row = view['current']
                if not row or row['state'] != 'interpretation':
                    result.append('select_indicators')
                if row:
                    result += ['indicator_next','complete_assessment','indicator_information','indicator_back']
                    if row['state'] != 'interpretation': result += ['indicator_scope','indicator_case']
                    if row['state'] != 'interpretation' and view.get('reusable_answers'): result.append('indicator_link')
                    if row['state'] == 'collecting': result += ['indicator_answer', 'indicator_finish']
                    if row['state'] == 'interpretation': result += ['indicator_confirm', 'indicator_correct', 'indicator_add_information']
                    if row['state'] == 'ready' and row['tool'] is None: result += ['indicator_suggest','indicator_finish']
                    if row['state'] in {'ready', 'review', 'complete'}: result.append('indicator_review')
                    if row['state'] != 'interpretation': result.append('indicator_edit')
        return result

    def prepare(self, action, data, *, city_answer=False):
        """Screen BEFORE retention, retry hashing, controller mutation or queueing."""
        cleaned = deepcopy(data)
        changed = False
        pre_screened=set()
        for key in {'start_assessment': ('use_case','area','organisation_or_unit','responsibilities','technical_object','object_version','intended_environment','materials_or_service','use_case_purpose','origin_destination_types_or_unknown','significant_unknowns'),
                    'indicator_scope': ('organisation_or_unit','responsibilities','technical_object','object_version','intended_environment'),
                    'chat_message': ('text',), 'chat_feedback': ('text',), 'chat_question_feedback': ('text',), 'indicator_add_information': ('text',), 'set_context': ('place', 'function'), 'answer': ('text',),
                    'correct_interpretation': ('text',), 'ask_information': ('question',),
                    'select_indicators': ('use_case','area','organisation_or_unit','responsibilities','technical_object','object_version','intended_environment'), 'indicator_answer': ('text',),
                    'indicator_correct': ('text',), 'indicator_review': ('explanation',)}.get(action, ()):
            try:
                require_clean(data[key])
                from ..privacy import screened_text_receipt
                pre_screened.add(screened_text_receipt(data[key]))
            except PrivacyError as exc:
                _log.warning('assessment_privacy_failure stage=input_screening category=input_privacy field_paths=%s entity_types=%s',
                             [key], sorted(exc.entity_types))
                if exc.preview is None:
                    raise APIError(exc.code, 503 if exc.code == 'privacy_unavailable' else 422) from None
                cleaned[key] = exc.preview
                changed = True
        if city_answer and action=='chat_message':
            # Full input already passed screening or produced a safe preview;
            # block/unavailable failures above cannot reach this extraction.
            from ..privacy import broad_city_preview
            try: city = broad_city_preview(data['text'])
            except PrivacyError as exc:
                raise APIError(exc.code,503 if exc.code=='privacy_unavailable' else 422) from None
            if city is not None and city != data['text']:
                cleaned['text']=city
                changed=True
        if action=='select_indicators':
            for key,text in data.get('use_case_fields',{}).items():
                try:
                    require_clean(text)
                    from ..privacy import screened_text_receipt
                    pre_screened.add(screened_text_receipt(text))
                except PrivacyError as exc:
                    if exc.preview is None: raise APIError(exc.code,422) from None
                    cleaned['use_case_fields'][key]=exc.preview
                    changed=True
        if changed:
            try: require_safe_data(cleaned,screening_receipts=pre_screened)
            except PrivacyError as exc: raise APIError(exc.code,422) from None
            text = cleaned.get('text', '')
            if '[private detail removed]' in text:
                words = re.findall(r'[\w]+', text.replace('[private detail removed]', '').casefold())
                if not words or set(words) <= set('my home address is at i live the'.split()):
                    raise APIError('privacy', 422)
        # Controlled-looking request strings must not smuggle credentials into
        # receipts or jobs before the controller validates their membership.
        try:
            require_safe_data(cleaned,screening_receipts=pre_screened)
        except PrivacyError as exc:
            _log.warning('assessment_privacy_failure stage=input_screening category=input_privacy entity_types=%s field_paths=%s',
                         sorted(exc.entity_types), sorted({row.get('field_path', 'root') for row in exc.findings}))
            raise APIError(exc.code, 503 if exc.code == 'privacy_unavailable' else 422) from None
        return cleaned, changed

    def validate_action(self, engine, action, data):
        if action == 'chat_question_feedback':
            chat=chat_session(engine)
            question_id=data.get('question_id')
            if question_id is None and data.get('question_number') is not None:
                # Compatibility for older clients. New clients bind feedback to
                # the immutable original assistant message ID.
                question_id=f"m{data['question_number']}"
            message=next((m for m in (chat.messages if chat else []) if m.get('id')==question_id),None)
            from ..chat_session import question_feedback_eligible
            if not question_id or not message or not question_feedback_eligible(message):
                raise APIError('invalid_action',409)
        elif action == 'start_assessment':
            baseline=engine.general.instrument
            if data['city'] not in baseline['cities'] or data['stakeholder_role'] not in baseline['stakeholders']:
                raise APIError('invalid_request')
            if data.get('scenario_id') and data['discussion_status']!='illustrative' and data.get('discussion_choice')!='example':
                raise APIError('invalid_request')
        elif action == 'set_context':
            options = engine.general.instrument
            if any(data[key] not in options[group] for key, group in
                   [('perspective', 'perspectives'), ('role', 'stakeholders'), ('city', 'cities')]):
                raise APIError('invalid_request')
        elif action == 'select_scenario':
            if data['scenario_id'] not in {row['id'] for row in engine.scenario_options()}:
                raise APIError('invalid_action', 409)
        elif action=='indicator_case':
            if data['scenario_id'] is not None and data['scenario_id'] not in {r['id'] for r in engine.indicator_view()['illustrative_options']}:
                raise APIError('invalid_action',409)
        elif action == 'acknowledge':
            if not any(row['id'] == data['exposure_id'] and not row['acknowledged'] for row in engine.information_exposures):
                raise APIError('invalid_action', 409)
        elif action == 'select_indicators':
            view = engine.indicator_view()
            known = {i['indicator_id'] for i in view.get('coverage', [])}
            if not view.get('available') or set(data['indicator_ids']) - known or len(set(data['indicator_ids'])) != len(data['indicator_ids']):
                raise APIError('invalid_action', 409)
        elif action == 'indicator_review':
            group = engine.indicators
            ids = {s['id'] for s in group.scale(group.current_id)} if group and group.current else set()
            if not group or data['revision'] != group.revision or (data.get('statement_id') is not None and data['statement_id'] not in ids):
                raise APIError('stale_action', 409)
        elif action == 'indicator_next':
            if data['indicator_id'] not in engine.indicators.selected:
                raise APIError('invalid_action', 409)
        elif action == 'edit_answer':
            phase = engine.general if data['stage'] == 'general' else engine.scenario
            if not phase or not any(row['id'] == data['event_id'] and row['active'] and row['confirmed'] for row in phase.events):
                raise APIError('invalid_action', 409)

    def clients(self, engine, deadline):
        if chat_session(engine) is not None and not self.clients_factory:
            from ..chat_client import ChatClient
            from ..indicator_client import IndicatorClient
            from ..chat_score import ChatScoreClient
            if (self.provider is not None and not engine.synthetic
                    and getattr(self.provider, 'usage_mode', '') != 'approved_research'):
                raise APIError('invalid_action', 409)
            clients = {'chat': ChatClient(provider=self.provider), 'indicator': IndicatorClient(provider=self.provider),
                       'chat_score': ChatScoreClient(provider=self.provider)}
        elif self.clients_factory:
            clients = self.clients_factory(engine)
        else:
            from ..baseline_client import BaselineClient
            from ..conversation_planner import PlannerClient
            from ..readiness_retrieval import ExplanationClient
            from ..readiness_score import WorkbookScoreClient
            from ..indicator_client import IndicatorClient
            clients = {'baseline': BaselineClient(), 'planner': PlannerClient(prompt=engine.planner_prompt),
                       'information': ExplanationClient(), 'score': WorkbookScoreClient(), 'indicator': IndicatorClient()}
        if self.provider is not None and chat_session(engine) is not None:
            from ..assessment_permissions import configure_clients
            permissions=configure_clients(chat_session(engine),clients,self.provider)
            from ..execution_trace import emit
            emit('assessment.permissions',data={stage:{key:value for key,value in row.items()
                if key!='required_source_hashes'}|{'required_source_hash_count':len(row['required_source_hashes'])}
                for stage,row in permissions.items()})
        for client in clients.values():
            if client is not None:
                client.external_deadline = deadline
                if hasattr(client, 'bind_session'):
                    provenance=getattr(chat_session(engine),'reconstruction_provenance',None) or {}
                    client.bind_session(engine.session_id, engine.edit_epoch,
                        billing_identity=provenance.get('original_session_id'),
                        billing_allocation='recovery' if provenance.get('record_id') else 'public')
        return clients

    def apply(self, engine, action, data, deadline):
        if not self.fixture:
            self.readiness()
            if engine.corpus_sha256 != sha256(json.dumps(self._collection, sort_keys=True, ensure_ascii=False).encode()).hexdigest():
                raise APIError('source_unavailable', 503)
        chat = chat_session(engine)
        if action == 'chat_feedback':
            if chat is None or chat.stage!='ended' or not chat.participant_review:
                raise APIError('invalid_action',409)
            try: chat.record_reviewer_feedback(data.get('text',''))
            except ValueError: raise APIError('invalid_action',409) from None
            return None
        if action == 'chat_question_feedback':
            if chat is None:
                raise APIError('invalid_action',409)
            try: chat.record_question_feedback(data.get('question_id') or data.get('question_number'),data.get('text',''))
            except ValueError: raise APIError('invalid_action',409) from None
            return None
        clients = self.clients(engine, deadline)
        returned = None
        try:
            if action == 'chat_resume':
                if chat is None or not getattr(chat,'recovery_pending_resume',False):
                    raise APIError('invalid_action',409)
                row=next((item for item in chat.messages if item.get('id')==chat.recovery_resume_after
                          and item.get('role')=='respondent'
                          and item.get('evidence_status')=='candidate_unreviewed'),None)
                if row is None:
                    raise APIError('invalid_action',409)
                from ..natural_turn import run_turn
                chat.recovery_pending_resume=False
                chat.revision+=1
                run_turn(chat,row['text'],clients.get('chat'),clients.get('indicator'),
                         clients.get('chat_score'),retry_row=row)
            elif action == 'chat_assessment_retry':
                if chat is None:
                    raise APIError('invalid_action',409)
                try:chat.retry_assessment(clients.get('indicator'),clients.get('chat_score'))
                except ValueError:raise APIError('invalid_action',409) from None
            elif action == 'chat_message':
                from ..chat_session import direct_intent
                if direct_intent(data['text'])=='example':
                    from ..conversation_corpus import retrieve_scenarios
                    city=(chat.context['city'] or '').lower()
                    locality=next((c for c in ('madrid','milan','coimbra') if c in city),'other')
                    context={'perspective':'organisation' if chat.profile=='organisational' else 'personal',
                             'stakeholder_category':'withheld','language':'en','city':locality}
                    cards=retrieve_scenarios(chat.corpus,context)
                    chat.show_case(data['text'],cards[0] if cards else None)
                else:
                    chat.send(data['text'], clients.get('chat'), clients.get('indicator'), clients.get('chat_score'))
            elif action == 'set_context':
                engine.set_context(**data)
            elif action == 'answer':
                engine.answer(data['text'], clients['baseline'], clients.get('planner'), data['control'])
            elif action == 'confirm_answer':
                engine.confirm_answer(clients.get('planner'))
            elif action == 'correct_interpretation':
                engine.correct_interpretation(data['text'], clients['baseline'])
            elif action == 'accept_scenario':
                engine.accept_scenario(clients.get('planner'))
            elif action == 'ask_information':
                engine.ask_information(data['question'], clients.get('information'))
            elif action == 'provisional_estimate':
                engine.provisional_estimate(clients['score'])
            elif action == 'indicator_answer':
                engine.indicator_answer(data['text'], clients['indicator'], data['control'])
            elif action == 'indicator_add_information':
                engine.indicator_add_information(data['text'], clients['indicator'])
            elif action == 'indicator_correct':
                engine.indicator_correct(data['text'], clients['indicator'])
            elif action == 'indicator_suggest':
                engine.indicator_suggest(clients['indicator'])
            elif action == 'indicator_back':
                returned = engine.indicator_back()
            elif action == 'indicator_edit':
                returned = engine.indicator_edit(**data)
            elif action == 'edit_answer':
                candidates = engine.general if data['stage'] == 'general' else engine.scenario
                if not candidates or not any(e['id'] == data['event_id'] and e['active'] and e['confirmed'] for e in candidates.events):
                    raise APIError('invalid_action', 409)
                returned = engine.edit_answer(**data)
            elif action == 'acknowledge':
                if not any(e['id'] == data['exposure_id'] and not e['acknowledged'] for e in engine.information_exposures):
                    raise APIError('invalid_action', 409)
                engine.acknowledge(**data)
            elif action == 'back':
                returned = engine.back()
            else:
                getattr(engine, action)(**data)
            return returned if isinstance(returned, str) else None
        finally:
            # No mutable client, raw response cache or request metrics survive a job.
            for client in clients.values():
                if client is not None:
                    for key in ('last_trace', '_request_cache', '_token_count_cache', 'last_settings', '_accepted_wire'):
                        if hasattr(client, key):
                            setattr(client, key, None if key == '_accepted_wire' else {} if 'cache' in key or key == 'last_settings' else [])

    def present(self, engine, session_id, version):
        chat = chat_session(engine)
        if chat is not None:
            from ..research_record import participant_view
            view = participant_view(chat) if chat.architecture_v2 else chat.view()
            return screened_export({'id': session_id, 'version': version, 'state': 'chat',
                'allowed_actions': self.allowed(engine), 'chat': view}, engine)
        pending = engine.pending
        q = question(engine.current_question)
        if q and q.get('format') == 'selection':
            q['options'] = deepcopy(engine.general.instrument['familiarity'])
        answers = []
        for stage, phase in [('general', engine.general), ('scenario', engine.scenario)]:
            if phase:
                answers.extend({'stage': stage, 'id': e['id'], 'question_text': e['question']['question_text'],
                                'text': e['text'], 'confirmed': e['confirmed']}
                               for e in phase.events if e['active'] and e['confirmed'])
        data = dict(id=session_id, version=version, state=engine.state, stage=engine.stage,
                    allowed_actions=self.allowed(engine), question=q,
                    pending=None if not pending else {
                        **fields(pending, ('id', 'text', 'interaction', 'interpretation_status')),
                        'question': question(pending.get('question')),
                        'interpretations': list(dict.fromkeys(c['interpretation'] for c in pending.get('claims', [])))},
                    respondent=deepcopy(engine.respondent), scenario=scenario(engine.card),
                    scenarios=[scenario(row) for row in engine.scenario_options()] if engine.stage == 'offer' else [],
                    information=[information(row) for row in engine.information_exposures], answers=answers,
                    summary=engine.respondent_summary(),
                    evidence=[fields(row, CLAIM_FIELDS) for row in engine.profile()['claims']],
                    qualitative_assessment=engine.qualitative_assessment(),
                    results={'crl': None, 'trl': None, 'orl': None, 'srl': None,
                             'provisional_citizen_estimate': estimate(engine._provisional)},
                    privacy_notice=NOTICE, indicator_assessment=engine.indicator_view())
        value = SessionView(**data).model_dump()
        return screened_export(value, engine)

    def export(self, engine):
        chat = chat_session(engine)
        if chat is not None:
            if chat.architecture_v2:
                from ..research_record import participant_export
                return participant_export(chat)
            return screened_export({'export_profile': 'browser_evidence', 'api_version': API_VERSION,
                'session_id': engine.session_id, 'conversation': chat.export()}, engine)
        # Screen the engine's authoritative export first, then project its assessment
        # evidence. No operational diagnostics, paths or prompts enter the download.
        raw = engine.export()
        omitted = {'inference', 'selection_decisions', 'planning_actions', 'planner_metrics',
                   'model_provenance', 'prompt_hashes', 'prompts', 'prompt', 'last_settings',
                   'diagnostics', 'trace', 'settings', 'base_url', 'endpoint', 'local_path',
                   'path', 'file_sha256', 'instrument', 'handoff', 'anchor_review'}

        def project(value):
            if isinstance(value, dict):
                return {key: project(item) for key, item in value.items() if key not in omitted}
            if isinstance(value, list):
                return [project(item) for item in value]
            return deepcopy(value)

        keys = ('assessment_mode', 'privacy_contract', 'session_id', 'state', 'respondent_context',
                'scenario_decision', 'baseline', 'scenario', 'confirmed_baseline_history',
                'initial_confirmed_profile', 'final_profile', 'confirmed_final_snapshots',
                'changes', 'proposal_views', 'topic_memory_version', 'topic_memory',
                'qualitative_assessment', 'respondent_summary', 'objective_registry_version', 'indicator_assessment',
                'information_exposures', 'pre_information_snapshots', 'unresolved_attempt',
                'failure_history', 'superseded_scenarios', 'stop_reason', 'numerical_crl',
                'numerical_srl', 'numerical_orl', 'numerical_trl', 'numerical_reason')
        result = project(fields(raw, keys))
        result.update(schema_version='1.0.0', export_profile='browser_evidence', api_version=API_VERSION,
                      engine_schema_version=raw['schema_version'],
                      selected_scenario=scenario(raw.get('selected_scenario')),
                      suggested_scenario=scenario(raw.get('suggested_scenario')),
                      provisional_citizen_estimate=estimate(raw.get('provisional_citizen_estimate')),
                      corpus_provenance={'version': engine.collection['version'],
                                         'sources': [source(row) for row in engine.collection['sources']]},
                      provenance={**fields(engine.provenance, ('code_commit', 'working_tree_dirty', 'code_snapshot_sha256')),
                                  'file_sha256': {'api_snapshot': sha256(
                          b''.join(p.name.encode() + b'\0' + p.read_bytes()
                                   for p in sorted(Path(__file__).parent.glob('*.py')))).hexdigest()}})
        return screened_export(result, engine)
