"""Transcript handoff validation: screened source messages remain authoritative."""
from copy import deepcopy

import pytest

from iam_sra.assessment import AssessmentError
from iam_sra.assessment_evidence import review_transcript
from iam_sra.chat_session import ChatSession
from indicator_fixtures import bank


def prepared(profile='organisational'):
    chat=ChatSession(bank(),synthetic=True)
    chat.architecture_v2=True
    chat.profile=profile
    chat.objective='remit' if profile=='organisational' else 'technical_object'
    chat._user('B',False,'profile_selection',evidence_status='interaction_only')
    chat._user('Coimbra',False,'answer',evidence_status='interaction_only')
    answer=('Our medical logistics unit plans sample transport; no service has been started.'
            if profile=='organisational' else
            'I tested container version 0.3 in a controlled laboratory only.')
    row=chat._user(answer,act='answer',evidence_status='candidate_unreviewed')
    chat._assistant('A drone is an aircraft without a pilot inside.',act='natural_reply')
    chat.messages[-1]['model_generated']=True
    chat.exposures.append({'id':'x1','text':chat.messages[-1]['text'],'prior_knowledge':False,
                           'newly_supplied_information':True,'message_id':chat.messages[-1]['id']})
    return chat,row


class Reviewer:
    def __init__(self,result):self.result=result;self.last_metrics={'generation_calls':1}
    def review_transcript(self,payload):
        self.payload=payload
        return self.result(payload)


def test_review_accepts_exact_screened_messages_and_scope_references():
    chat,row=prepared()
    def result(payload):
        assert row['id'] in payload['respondent_ids']
        assert chat.messages[-1]['id'] not in payload['respondent_ids']
        return {'messages':[{'evidence_id':row['id'],'disposition':'testimony',
                             'modes':['hypothetical_or_normative','uncertain']}],
                'scope':[{'field':'organisation_or_unit','evidence_ids':[row['id']]},
                         {'field':'responsibilities','evidence_ids':[row['id']]}]}
    reviewed=review_transcript(Reviewer(result),chat)
    assert [item['id'] for item in reviewed]==[row['id']]
    assert reviewed[0]['text']==row['text']
    assert reviewed[0]['assessment_evidence_modes']==['hypothetical_or_normative','uncertain']
    assert chat.context['organisation_or_unit']==row['text']
    assert chat.context['responsibilities']==row['text']
    assert chat.context['scope_evidence_ids']=={'organisation_or_unit':[row['id']],'responsibilities':[row['id']]}
    assert chat.exposures[0]['prior_knowledge'] is False


def test_origin_annotations_are_retained_and_missing_or_invalid_origin_is_unknown():
    chat,row=prepared('citizen')
    reviewer=Reviewer(lambda payload:{'messages':[
        {'evidence_id':row['id'],'disposition':'mixed','modes':['reported'],
         'origins':['prompted_elaboration','post_information_reasoning','invented-origin']}],
        'scope':[]})
    review_transcript(reviewer,chat)
    decision=chat.assessment_evidence_review['messages'][0]
    assert decision['origins']==['prompted_elaboration','post_information_reasoning']
    assert chat.active_evidence()[0]['text']==row['text']

    chat2,row2=prepared('citizen')
    review_transcript(Reviewer(lambda payload:{'messages':[
        {'evidence_id':row2['id'],'disposition':'testimony','modes':['reported']}],
        'scope':[]}),chat2)
    assert chat2.assessment_evidence_review['messages'][0]['origins']==['uncertain_origin']


@pytest.mark.parametrize('bad_review', [
    lambda payload:{'messages':[],'scope':[]},
    lambda payload:{'messages':[{'evidence_id':'m999','disposition':'testimony','modes':['reported']}],'scope':[]},
    lambda payload:{'messages':[{'evidence_id':payload['respondent_ids'][0],
        'disposition':'not_a_valid_disposition','modes':['reported']}],'scope':[]},
])
def test_invalid_review_fails_closed_without_accepting_evidence_or_scope(bad_review):
    chat,row=prepared()
    before=deepcopy(chat.context)
    with pytest.raises(AssessmentError):
        review_transcript(Reviewer(bad_review),chat)
    assert chat.active_evidence()==[]
    assert chat.context==before
    assert row['evidence_status']=='candidate_unreviewed'


def test_missing_assessment_reviewer_never_promotes_raw_transcript():
    chat,row=prepared('citizen')
    with pytest.raises(AssessmentError,match='evidence review is unavailable'):
        review_transcript(None,chat)
    assert chat.active_evidence()==[]
    assert row['evidence_status']=='candidate_unreviewed'


def test_optional_scope_and_mode_annotations_do_not_discard_valid_transcript_review():
    chat,row=prepared()
    def result(payload):
        return {'messages':[{'evidence_id':row['id'],'disposition':'testimony',
                             'modes':['not_a_registered_mode']}],
                'scope':[{'field':'organisation_or_unit','evidence_ids':['m999']},'malformed']}
    reviewed=review_transcript(Reviewer(result),chat)
    assert [item['id'] for item in reviewed]==[row['id']]
    assert chat.context['scope_status']=='not_established'
    assert chat.assessment_evidence_review['ignored_scope_annotations']==2
    assert reviewed[0]['assessment_evidence_modes']==[]


def test_review_uses_active_correction_and_preserves_its_uncertainty():
    chat,row=prepared('citizen')
    chat._apply_correction(row,'I need to correct that: I have not tested any container.')
    correction=next(item for item in chat.respondent_messages() if item.get('act')=='correction')
    def result(payload):
        assert payload['respondent_ids']==[correction['id']]
        return {'messages':[
            {'evidence_id':correction['id'],'disposition':'testimony','modes':['reported','uncertain']}],
            'scope':[]}
    reviewed=review_transcript(Reviewer(result),chat)
    assert [item['id'] for item in reviewed]==[correction['id']]
    assert reviewed[0]['text']==correction['text']
    assert row['id'] not in {item['id'] for item in chat.active_evidence()}
