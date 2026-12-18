"""Versioned research representation. Never use as a browser response."""
from copy import deepcopy
from typing import Literal

from pydantic import Field, model_validator

from .fn_indicator_report import indicator_rows
from .privacy import screened_export
from .schemas import Strict

SCHEMA_VERSION = 'iam-sraa-research-1.0.0'


class EvidenceReference(Strict):
    id: str
    text: str
    objective_id: str | None
    active: bool
    revision: int
    evidence_status: str
    information_exposure_ids: list[str]
    evidence_origins: list[str] = Field(default_factory=list)
    interpretations: list[dict] = Field(default_factory=list)


class IndicatorRecord(Strict):
    indicator_id: str
    profile: str | None
    status: Literal['not_explored', 'not_applicable', 'insufficient_evidence', 'unavailable',
                    'provisional_model_assessment', 'reviewed_accepted', 'invalidated']
    applicability: Literal['applicable', 'not_applicable', 'undetermined']
    level: int | None = Field(ge=1, le=9)
    statement_id: str | None
    citations: list[dict[str, str]]
    bank_version: str
    source: dict
    policy_version: str
    evidence_revision: int
    aggregation_eligible: bool
    bank_sha256: str | None = None
    reason: str | None = None
    statement_source: dict | None = None
    comparison: dict | None = None

    @model_validator(mode='after')
    def valid_level(self):
        assessed = self.status in {'provisional_model_assessment', 'reviewed_accepted'}
        if assessed != (self.level is not None and self.statement_id is not None):
            raise ValueError('Only assessed indicators carry registered levels.')
        if not assessed and (self.level is not None or self.statement_id is not None):
            raise ValueError('Unassessed indicators do not carry a score.')
        if assessed and (not self.citations or not self.statement_source or self.applicability != 'applicable'):
            raise ValueError('Each assessed indicator needs source provenance and applicable evidence.')
        if self.aggregation_eligible and self.status != 'reviewed_accepted':
            raise ValueError('Aggregation requires an independently reviewed assessment.')
        return self


class ResearchRecord(Strict):
    schema_version: Literal[SCHEMA_VERSION]
    session_id: str
    classification: Literal['synthetic', 'unlabelled_not_verified']
    profile: str | None
    profile_assessment: dict | None
    indicator_assessments: list[IndicatorRecord] = Field(min_length=15, max_length=15)
    fn_coverage: dict
    assessment_evidence_review: dict | None
    evidence_references: list[EvidenceReference]
    information_exposures: list[dict]
    participant_review: dict | None
    assessment_scope: dict
    model_provenance: dict
    scoring_policy_version: str
    source_versions: dict
    assessment_revision: int
    aggregation_eligibility: dict
    assessment_history: list[dict]
    conversation: list[dict]
    reviewer_feedback: dict | None
    question_feedback: dict
    metrics: list[dict]
    operational_metrics: dict = Field(default_factory=dict)

    @model_validator(mode='after')
    def valid_references(self):
        if len({r.indicator_id for r in self.indicator_assessments}) != 15:
            raise ValueError('Indicator IDs must be unique.')
        if len({r.id for r in self.evidence_references}) != len(self.evidence_references):
            raise ValueError('Evidence IDs must be unique.')
        active = {r.id: r.text for r in self.evidence_references if r.active}
        citations = [c for row in self.indicator_assessments for c in row.citations]
        if self.profile_assessment and self.profile_assessment.get('status') == 'suggested':
            citations.extend(self.profile_assessment.get('citations', []))
        if any(not c.get('quote') or c['quote'] not in active.get(c.get('evidence_id'), '') for c in citations):
            raise ValueError('Current assessment citations must resolve to active original words.')
        return self


def research_record(chat):
    if chat.withdrawn or not chat.architecture_v2:
        raise ValueError('No architecture-v2 research record is available.')
    result = chat.export()
    profile_result=result.get('suggestion') or {}
    outcome=profile_result.get('scoring_outcome','')
    actually_scored=(profile_result.get('status')=='suggested' or
        outcome.startswith('model_abstention') or outcome in {'invalid_model_output','scoring_model_error',
                                                              'validated_score_reused'})
    result_policy=(profile_result.get('scoring_policy_version') if actually_scored else None)
    if not result_policy:
        result_policy=('legacy_unversioned' if profile_result.get('level') is not None else 'not_scored')
    origins_by_id={row['evidence_id']:row.get('origins',['uncertain_origin'])
                   for row in (result.get('assessment_evidence_review') or {}).get('messages',[])}
    indicators = indicator_rows(chat)
    bank_statements = {row['id']: row for row in chat.bank['statements']}
    for item in indicators:
        if item['level'] is None:
            continue
        statement = bank_statements.get(item['statement_id'])
        if (not statement or item['indicator_id'] != statement['indicator_id'] or chat.profile != statement['profile']
                or item['level'] != statement['level'] or item['statement_source'] != statement['source']
                or item['source'] != chat.bank['source'] or item['bank_version'] != chat.bank['bank_version']):
            raise ValueError('The current indicator result is inconsistent with the registered scale.')
    record = ResearchRecord(
        schema_version=SCHEMA_VERSION, session_id=chat.session_id, classification=result['classification'],
        profile=chat.profile, profile_assessment=result['suggestion'], indicator_assessments=indicators,
        fn_coverage=result['fn_interview'], evidence_references=[
            {**{key: row[key] for key in EvidenceReference.model_fields
                if key not in {'interpretations','evidence_origins'}},
             'evidence_origins':origins_by_id.get(row['id'],['uncertain_origin']),
             'interpretations':[deepcopy(a) for a in chat.annotations if a['evidence_id']==row['id']]} for row in chat.messages
            if row['role'] == 'respondent' and row['evidence_status'] == 'respondent_provided'],
        assessment_evidence_review=result.get('assessment_evidence_review'),
        information_exposures=result['information_exposures'], participant_review=result['participant_review'],
        assessment_scope={**result['context'], 'use_case': 'healthcare_drone_logistics'},
        model_provenance={**result['model_provenance'], 'inference_configuration': result['inference_configuration']},
        # Preserve the policy that actually produced the assessment. Historical
        # results without a policy tag remain explicitly unversioned.
        scoring_policy_version=result_policy,
        source_versions=result['source_versions'], assessment_revision=chat.revision,
        aggregation_eligibility={'eligible': False, 'reason': 'requires_independent_review_and_approved_policy'},
        assessment_history=result['initial_results'], conversation=result['messages'],
        reviewer_feedback=result['reviewer_feedback'], question_feedback=result['question_feedback'],
        metrics=result['observable_metrics'],operational_metrics=result['operational_metrics'])
    return screened_export(record.model_dump(), chat)


def participant_view(chat):
    value = chat.view()
    def public_scale(scale):
        return {'anchors': [{key: row[key] for key in ('level', 'label', 'description')}
                            for row in scale['anchors']]}
    for message in value['messages']:
        if 'scale' in message:
            message['scale'] = public_scale(message['scale'])
    if value['scale']:
        value['scale'] = public_scale(value['scale'])
    for name in ('suggestion', 'initial_suggestion'):
        item = value[name]
        if item:
            public={key:item[key] for key in ('status','level','explanation','boundary','gaps') if key in item}
            anchor=item.get('anchor')
            if isinstance(anchor,dict) and isinstance(anchor.get('label'),str):
                public['anchor']={'label':anchor['label']}
            citations=item.get('citations')
            if isinstance(citations,list):
                public['citations']=[{'evidence_id':row['evidence_id']} for row in citations
                                     if isinstance(row,dict) and isinstance(row.get('evidence_id'),str)][:4]
            estimate=item.get('model_estimate')
            if isinstance(estimate,dict):
                public['model_estimate']={key:estimate[key] for key in ('status','profile_code','level','anchor_label')
                                          if key in estimate}
            value[name]=public
        else:value[name]=None
    value['summary'] = [{key:row[key] for key in ('quote','question') if key in row}
                        for row in value['summary'] if 'quote' in row]
    value['answer_processing'].pop('evidence_id', None)
    for key in ('depth_selection', 'depth_history'):
        value.pop(key, None)
    if value['participant_review']:
        value['participant_review'] = {key: value['participant_review'][key]
                                        for key in ('text', 'status', 'choice', 'validation', 'preferred_level',
                                            'reason_text', 'reason_is_readiness_evidence', 'independent_validation',
                                            'model_result_revision')
                                        if key in value['participant_review']}
    value['conversation_ui'] = 'free_text'
    return value


def participant_export(chat):
    return screened_export({'export_profile': 'participant_conversation', 'session_id': chat.session_id,
                            'classification': 'synthetic' if chat.synthetic else 'unlabelled_not_verified',
                            'conversation': participant_view(chat)}, chat)
