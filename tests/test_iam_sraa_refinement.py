"""Focused regressions for the source-aware natural-interview refinement.

Execute under the repository test environment with existing FN/private fixtures.
All respondents and permitted sources here are fictional.
"""
import json
from hashlib import sha256

from iam_sra.chat_client import ChatClient
from iam_sra.chat_session import ChatSession
from iam_sra.inference import MockProvider
from iam_sra.knowledge_tool import search_tool
from indicator_fixtures import bank


def _response(reply, **kwargs):
    result = dict(reply=reply, action='respond', next_goal_id=None, coverage=[],
                  topics=[], priorities=None, context_facts=[], information_exposures=[])
    result.update(kwargs)
    return result


def _session():
    chat = ChatSession(bank(), synthetic=True)
    chat.architecture_v2 = True
    chat.fn.strategy = 'model_led_fn'
    chat.profile = 'citizen'
    chat.context['city'] = 'Coimbra'
    chat.objective = 'open_priorities'
    chat.fn.record('area', None, 'explored')
    chat.fn.record('drone_recognition', None, 'unknown', 'uncertain')
    return chat


def _fictional_collection(tmp_path, monkeypatch):
    passage = dict(id='fictional-overview',
                   text='This fictional IAM-CC style project studies societal readiness for healthcare deliveries.',
                   search_text='IAM CC project purpose societal readiness medical logistics',
                   source=dict(document='fictional-study', sha256='a'*64,
                               locator='paragraph 1', version='fictional-v1',
                               source_status='fictional_example'),
                   permitted_use=['citizen_explanation'],
                   remote_processing_allowed=True, data_sharing_allowed=True)
    path = tmp_path / 'knowledge.json'
    path.write_text(json.dumps({'schema_version':'iam-shareable-knowledge-1','passages':[passage]}))
    monkeypatch.setenv('IAM_SHAREABLE_KNOWLEDGE_FILE', str(path))
    monkeypatch.setenv('IAM_SHAREABLE_KNOWLEDGE_SHA256', sha256(path.read_bytes()).hexdigest())
    return passage


def test_iamcc_overview_query_can_retrieve_approved_fictional_source(tmp_path, monkeypatch):
    passage = _fictional_collection(tmp_path, monkeypatch)
    result = search_tool(None, {'query':'What is IAM-CC?'}, remote=True, shared=True)
    assert result['status'] == 'retrieved'
    assert result['passages'][0]['id'] == passage['id']
    assert result['passages'][0]['location_scope'] == 'general_not_city_verified'


def test_city_neutral_source_never_claims_local_verification(tmp_path, monkeypatch):
    _fictional_collection(tmp_path, monkeypatch)
    result = search_tool(None, {'query':'What is IAM-CC?', 'city':'Madrid'}, remote=True, shared=True)
    assert result['passages']
    assert result['passages'][0]['location_scope'] == 'general_not_city_verified'


def test_transition_repair_keeps_original_visible_explanation_exposure():
    chat = _session()
    answer = 'Noise worries me. Who handles complaints?'
    explanation = 'I cannot verify a particular local complaints procedure.'
    start = answer.index('Who handles complaints?')
    calls = []

    def scripted(_system, payload, _schema):
        request = json.loads(payload)
        calls.append(request)
        if 'rejected_transition' in request:
            # The repair keeps the exact explanation but forgets its metadata.
            # The application must preserve the earlier valid annotation.
            return _response(explanation + ' We can explore the noise concern further.')
        return _response(
            explanation + ' What would reassure you?',
            action='ask', next_goal_id='routine_operation',  # deliberately ineligible
            coverage=[{'goal':'open_priorities', 'evidence_id':request['current_answer_id'],
                       'quote':'Noise worries me.', 'status':'explored', 'answer_kind':'substantive'}],
            topics=[{'topic':'Noise', 'quote':'Noise worries me.', 'topic_type':'concern'}],
            information_exposures=[{'text':explanation, 'category':'accountability',
                                   'request_span':[start, len(answer)], 'source_ids':[]}],
        )

    chat.send(answer, ChatClient(provider=MockProvider(scripted)))
    assert len(calls) == 2
    assert chat.fn.coverage['open_priorities']['status'] == 'explored'
    assert chat.messages[-1]['text'].startswith(explanation)
    assert any(e['text'] == explanation and not e['prior_knowledge'] for e in chat.exposures)


def test_unretained_explanation_is_not_carried_over():
    chat = _session()
    answer = 'Who handles complaints?'
    explanation = 'I cannot verify a local complaints procedure.'
    calls = []
    def scripted(_system, payload, _schema):
        request = json.loads(payload)
        calls.append(request)
        if 'rejected_transition' in request:
            return _response('I understand the question. We can discuss expectations instead.')
        return _response(explanation + ' What matters most?', action='ask',
                         next_goal_id='routine_operation', information_exposures=[
                             {'text':explanation, 'category':'accountability',
                              'request_span':[0,len(answer)], 'source_ids':[]}])
    chat.send(answer, ChatClient(provider=MockProvider(scripted)))
    assert len(calls) == 2
    assert not any(e['text'] == explanation for e in chat.exposures)
