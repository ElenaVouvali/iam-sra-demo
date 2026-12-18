"""Focused offline checks for the FN completion and participant-review changes."""
from iam_sra.chat_session import (
    ChatSession, _declines_assessment, _requests_assessment_result,
    _requests_finish, direct_intent, participant_review_intent,
    question_feedback_eligible,
)
from iam_sra.api.session_repository import encode, restore
from indicator_fixtures import bank


def chat(profile='citizen'):
    item=ChatSession(bank(),synthetic=True)
    item.architecture_v2=True
    item.profile=profile
    item.stage='conversation'
    item.objective='safety'
    item.context['language']='en'
    return item


def test_stage_aware_finish_and_score_requests():
    assert _requests_finish('I am out of time')
    assert _requests_finish('Safety matters most, but I need to leave now')
    assert not _requests_finish('Drone flights should stop at night')
    assert not _requests_finish("I don't want to stop yet")
    assert _requests_assessment_result('Can I have my score now?')
    assert _requests_assessment_result('I would like to see my readiness level')
    assert _declines_assessment('Please finish without an assessment')
    assert direct_intent('I want to stop discussing noise and talk about safety') is None
    item=chat();item.send('Safety matters most, but I need to leave now',None)
    assert item.stage=='assessment_pending' and item.partial
    assert any(row.get('text','').startswith('Safety matters most') and row.get('evidence_status')=='candidate_unreviewed'
               for row in item.messages if row['role']=='respondent')
    assert item.messages[-1]['act']=='assessment_handoff'


def test_direct_assessment_request_hands_off_without_becoming_readiness_evidence():
    for text in ('Can I have my score now?','I want the score now','Θα ήθελα να δω το επίπεδό μου'):
        item=chat();item.send(text,None)
        assert item.stage=='assessment_pending'
        row=next(row for row in item.messages if row['role']=='respondent')
        assert row['act']=='assessment_request' and row['evidence_status']=='interaction_only'


def test_negated_quoted_conditional_and_uncertain_requests_never_start_assessment_or_agreement():
    for text in ('Δεν θέλω να δω το αποτέλεσμα', 'If I wanted my score now, I would ask.',
                 'I might want my score now', 'Can you explain why the result was chosen?'):
        assert not _requests_assessment_result(text),text
    assert _declines_assessment('Δεν θέλω να δω το αποτέλεσμα')
    for text in ('I do not want you to assume I agree', 'If I agreed, I would say so.',
                 'The example “I agree” does not describe my view.', 'I might agree, but I am unsure.',
                 'Δεν θέλω να υποθέσετε ότι συμφωνώ', 'Αν συμφωνούσα, θα το έλεγα.'):
        assert participant_review_intent(text)['kind']!='agreed',text
    assert participant_review_intent('I am not sure I agree')['kind']=='uncertain'


def test_greek_result_disagreement_keeps_level_and_giati_explanation():
    item=chat();item.context['language']='el';item.stage='review';item.review_step='self_assessment'
    anchor=item._rubric()['anchors'][5]
    item.suggestion={'status':'suggested','level':6,'anchor_id':anchor['id'],'anchor':anchor,'revision':4}
    text='Διαφωνώ, θα έλεγα επίπεδο 4 γιατί αυτό περιγράφει καλύτερα την εμπειρία μου.'
    intent=participant_review_intent(text)
    assert intent['kind']=='rejected' and intent['levels'][-1]==4
    assert intent['reason']=='αυτό περιγράφει καλύτερα την εμπειρία μου.'
    item._fn_review(text)
    assert item.stage=='ended'
    assert item.participant_review['status']=='disagreed'
    assert item.participant_review['preferred_level']==4
    assert item.participant_review['reason_text']=='αυτό περιγράφει καλύτερα την εμπειρία μου.'
    assert item.suggestion['level']==6
    assert item.export()['participant_review']['reason_text']=='αυτό περιγράφει καλύτερα την εμπειρία μου.'
    assert 'Κατέγραψα χωριστά' in item.messages[-1]['text']


def test_natural_result_validation_and_exportable_disagreement():
    item=chat();anchor=item._rubric()['anchors'][5]
    item.stage='review';item.review_step='self_assessment'
    item.suggestion={'status':'suggested','level':6,'anchor_id':anchor['id'],'anchor':anchor,'revision':4}
    item._fn_review('I agree, that sounds right')
    assert item.stage=='ended' and item.participant_review['status']=='agreed'
    assert item.participant_review['preferred_level']==6
    assert item.participant_review['readiness_evidence'] is False

    other=chat();other.stage='review';other.review_step='self_assessment'
    anchor=other._rubric()['anchors'][5]
    other.suggestion={'status':'suggested','level':6,'anchor_id':anchor['id'],'anchor':anchor,'revision':4}
    other._fn_review('I disagree; I would choose level 4 because this describes my situation better.')
    assert other.stage=='ended'
    review=other.export()['participant_review']
    assert review['status']=='disagreed' and review['preferred_level']==4
    assert 'describes my situation better' in review['reason_text']
    assert review['reason_is_readiness_evidence'] is False
    assert other.suggestion['level']==6


def test_scientific_abstention_can_resume_without_scoring_the_consent():
    class Client:
        provider=None
        knowledge_sources={}
        last_metrics={'generation_calls':1}
        def natural_turn(self,request,corpus=None):
            self.request=request
            return {'reply':'What would help you judge whether that information is reliable?',
                    'action':'continue','focus':None}
    item=chat();item.stage='review';item.review_step='insufficient_continuation'
    item.suggestion={'status':'abstained','level':None,'revision':3,'gaps':['Evidence reliability was not established.']}
    client=Client();item._fn_review('Yes, I can continue.',client=client)
    assert item.stage=='conversation'
    assert item.suggestion['status']=='abstained'
    assert item.messages[-1]['text']=='What would help you judge whether that information is reliable?'
    consent=next(row for row in item.messages if row.get('text')=='Yes, I can continue.')
    assert consent['evidence_status']=='interaction_only'


def test_greek_language_intents_and_feedback_punctuation():
    assert direct_intent('να σταματήσουμε')=='stop'
    assert direct_intent('να συνεχίσουμε αργότερα')=='pause'
    assert _requests_assessment_result('Θα ήθελα να δω το επίπεδό μου')
    assert _declines_assessment('Δεν θέλω την αξιολόγηση')
    assert participant_review_intent('Συμφωνώ, μου φαίνεται σωστό')['kind']=='agreed'
    assert participant_review_intent('Διαφωνώ, θα έλεγα επίπεδο 4')['kind']=='rejected'
    assert participant_review_intent('Δεν είμαι σίγουρη')['kind']=='uncertain'
    assert question_feedback_eligible({'role':'assistant','act':'natural_reply','text':'Πώς θα το αξιολογούσατε;','question_feedback_eligible':False})
    assert not question_feedback_eligible({'role':'assistant','act':'natural_reply','text':'Ευχαριστώ πολύ.','question_feedback_eligible':False})


def test_legacy_snapshot_gets_unknown_operational_timing_on_restore():
    item=chat()
    body=encode(item,generation=0,receipts={},pending=None,preview=None,retry=None)
    body['schema_version']=4
    for key in ('started_at','assessment_started_at','assessment_completed_at'):
        body['state'].pop(key)
    target=ChatSession(bank(),synthetic=True,session_id=item.session_id);target.architecture_v2=True
    restored=restore(target,body)
    assert restored.started_at is None
    assert restored.view()['operational_metrics']['interview_elapsed_seconds'] is None
    assert restored.limits=={'turns':None,'calls':None,'processing_seconds':None}
