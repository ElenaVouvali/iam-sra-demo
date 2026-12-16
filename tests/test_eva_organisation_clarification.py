"""Focused offline regressions for Eva's outstanding organisation feedback."""
from copy import deepcopy
from pathlib import Path

from iam_sra.chat_session import ChatSession
from iam_sra import chat_policy, chat_session
from iam_sra.fn_interview import specification
from iam_sra.natural_turn import NaturalTurn, VERSION
from indicator_fixtures import bank


def install_synthetic_rubrics(monkeypatch):
    sources={p:{'document':'fictional fixture','sha256':'a'*64,'version':'synthetic-v1'}
             for p in ('organisational','technical')}
    scales={p:[{'id':f'{p}-{n}','level':n,'description':f'Synthetic level {n}'} for n in range(1,10)]
            for p in sources}
    register={'version':'synthetic-v1','sources':sources}
    monkeypatch.setattr(chat_policy,'load_rubrics',lambda:(scales,register))
    monkeypatch.setattr(chat_session,'load_rubrics',lambda:(scales,register))


def organisation_node(profile='organisational'):
    flow=specification()['flows'][profile]
    return next(q for stage in flow for q in stage['questions'] if q['id']=='organisation_context')


def test_organisation_question_precedes_optional_nonidentifying_context(monkeypatch):
    install_synthetic_rubrics(monkeypatch)
    expected=('What kind of organisation do you work for? '
              'You do not need to name it; a brief description of its role and activities is sufficient.')
    for profile in ('organisational','technical'):
        node=organisation_node(profile)
        assert node['source_locator']=='page 2'
        assert node['canonical_question']=='What kind of organisation do you work for?'
        chat=ChatSession(bank(),synthetic=True);chat.profile=profile
        chat._ask_fn(node)
        assert chat.messages[-1]['text']==expected
        assert chat.messages[-1]['source']['locator']=='page 2'
        assert chat.messages[-1]['source']['wording']=='authored adaptation'


def test_model_led_organisation_question_also_places_clarification_after_question(monkeypatch):
    install_synthetic_rubrics(monkeypatch)
    chat=ChatSession(bank(),synthetic=True);chat.profile='organisational';chat.architecture_v2=True
    chat._ask_model_led(organisation_node(),'What kind of organisation do you work for?')
    text=chat.messages[-1]['text']
    assert text.startswith('What kind of organisation do you work for?')
    assert text.index('You do not need to name it')>text.index('?')
    assert chat.messages[-1]['source']['locator']=='page 2'


def test_interviewer_policy_neutrally_clarifies_material_inconsistency_without_new_turn_contract():
    prompt=(Path(__file__).parents[1]/'prompts/fn-interviewer-v2.txt').read_text().casefold()
    assert 'materially inconsistent' in prompt
    assert 'same organisation, service, activity, event or time period' in prompt
    assert 'at the next useful opportunity' in prompt
    assert 'correction, changed opinion, different context, uncertainty or change over time' in prompt
    assert 'do not accuse the participant' in prompt
    assert 'preserve both statements and their clarification' in prompt
    assert VERSION=='fn-natural-turn-3.5.0'
    assert set(NaturalTurn.model_fields)=={'reply','action','focus'}


def test_earlier_statement_and_later_clarification_remain_separate_history(monkeypatch):
    install_synthetic_rubrics(monkeypatch)
    chat=ChatSession(bank(),synthetic=True);chat.profile='organisational'
    original='Our unit was not involved in planning the service.'
    clarification='I should clarify: we joined the planning group the following year.'
    first=chat._user(original,True,'answer',evidence_status='candidate_unreviewed')
    second=chat._user(clarification,True,'answer',evidence_status='candidate_unreviewed')
    assert first['text']==original and second['text']==clarification
    assert [row['text'] for row in chat.respondent_messages()]==[original,clarification]


def test_prompt_revision_restores_old_session_without_rewriting_history(monkeypatch):
    install_synthetic_rubrics(monkeypatch)
    from iam_sra.api.session_repository import encode,restore
    old=ChatSession(bank(),synthetic=True);old.profile='organisational';old.architecture_v2=True
    old.inference_configuration['interviewer_prompt']='fn-natural-turn-3.4.0'
    old._assistant('What kind of organisation do you work for?',act='natural_reply')
    original='Our unit was not involved in planning the service.'
    clarification='I should clarify: we joined the planning group the following year.'
    old._user(original,True,'answer',evidence_status='candidate_unreviewed')
    old._user(clarification,True,'answer',evidence_status='candidate_unreviewed')
    body=encode(old,generation=0,receipts={},pending=None,preview=None,retry=None)
    historical=deepcopy(body)

    current=ChatSession(bank(),synthetic=True);current.architecture_v2=True
    current.inference_configuration['interviewer_prompt']=VERSION
    restore(current,body)
    assert body['state']['messages']==historical['state']['messages']
    assert [row['text'] for row in current.respondent_messages()]==[original,clarification]
    assert current.inference_configuration['interviewer_prompt']==VERSION
    assert any(event.get('event')=='interviewer_guidance_upgrade' and
               event.get('historical_results_unchanged') is True for event in current.routing_events)
