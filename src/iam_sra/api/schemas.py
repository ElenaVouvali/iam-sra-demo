"""Versioned transport contracts; no controller objects cross this boundary."""
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, UUID4

API_VERSION = '1.2.0'


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Empty(Strict):
    pass


class SessionStart(Strict):
    mode: Literal['legacy', 'chat'] = 'legacy'
    depth: Literal['short', 'extended'] = 'short'
    assisted: bool = False


class ChatMessage(Strict):
    text: str = Field(min_length=1, max_length=1800)


class ChatAssessmentRetry(Strict):
    request_text: str = Field(default='', max_length=1800)


class ChatFeedback(Strict):
    text: str = Field(default='', max_length=1200)


class ChatQuestionFeedback(Strict):
    question_id: str | None = Field(default=None, pattern=r'^m[1-9]\d{0,5}$')
    question_number: int | None = Field(default=None, ge=1, le=1000)
    text: str = Field(default='', max_length=1200)


class DeveloperAssessmentRetry(Strict):
    expected_version: int = Field(ge=0)
    # This request ID crosses an ordinary JSON boundary, where UUID values are
    # strings. Keep the public contract string-typed and validate its shape.
    request_id: str = Field(pattern=r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$')


class Context(Strict):
    perspective: str = Field(max_length=60)
    role: str = Field(max_length=80)
    city: str = Field(max_length=60)
    place: str = Field(default='', max_length=80)
    function: str = Field(default='', max_length=240)


class Answer(Strict):
    text: str = Field(default='', max_length=6000)
    control: Literal['answer', 'skip', 'unsure', 'decline'] = 'answer'


class Correction(Strict):
    text: str = Field(min_length=1, max_length=1500)


class Information(Strict):
    question: str = Field(min_length=1, max_length=300)


class Scenario(Strict):
    scenario_id: str = Field(min_length=1, max_length=100)


class Exposure(Strict):
    exposure_id: str = Field(min_length=1, max_length=100)


class EditAnswer(Strict):
    stage: Literal['general', 'scenario']
    event_id: str = Field(min_length=1, max_length=100)


class Preview(Strict):
    preview_id: str = Field(min_length=32, max_length=64)


class IndicatorScope(Strict):
    availability: Literal['ready_to_discuss','outside_role','no_technical_object_identified','not_applicable_explained'] = 'ready_to_discuss'
    organisation_or_unit: str = Field(default='', max_length=240)
    responsibilities: str = Field(default='', max_length=500)
    technical_object: str = Field(default='', max_length=240)
    object_version: str = Field(default='', max_length=100)
    intended_environment: str = Field(default='', max_length=240)
    component_scope: Literal['component','system','model','tool','concept','unsure'] = 'unsure'


class AssessmentStart(Strict):
    profile: Literal['citizen','organisational','technical']
    use_case: str = Field(default='', max_length=240)
    discussion_choice: Literal['general','service','example'] | None = None
    city: str = Field(default='other', max_length=60)
    area: str = Field(default='', max_length=80)
    stakeholder_role: str = Field(default='withheld', max_length=80)
    discussion_status: Literal['general','proposal','illustrative','pilot','operational','unsure'] = 'proposal'
    indicator_ids: list[str] | None = Field(default=None, min_length=1, max_length=15)
    organisation_or_unit: str = Field(default='', max_length=240)
    responsibilities: str = Field(default='', max_length=240)
    technical_object: str = Field(default='', max_length=240)
    object_version: str = Field(default='', max_length=100)
    intended_environment: str = Field(default='', max_length=240)
    component_scope: Literal['component','system','model','tool','concept','unsure'] = 'unsure'
    likert_enabled: bool = False
    materials_or_service: str = Field(default='', max_length=240)
    use_case_purpose: str = Field(default='', max_length=240)
    origin_destination_types_or_unknown: str = Field(default='', max_length=240)
    significant_unknowns: str = Field(default='', max_length=500)
    scenario_id: str | None = Field(default=None, max_length=100)


class IndicatorInformation(Strict):
    kind: Literal['definition','scale'] = 'definition'


class IndicatorLink(Strict):
    answer_ids: list[str] = Field(min_length=1, max_length=3)


class IndicatorCase(Strict):
    scenario_id: str | None = Field(default=None,max_length=100)


class IndicatorSelection(Strict):
    profile: Literal['citizen', 'organisational', 'technical'] = 'citizen'
    indicator_ids: list[str] = Field(min_length=1, max_length=15)
    context: Literal['general_understanding', 'illustrative_proposal', 'actual_experience']
    use_case: str = Field(default='', max_length=240)
    discussion_choice: Literal['general','service','example'] | None = None
    reuse_answers: dict[str, list[str]] = Field(default_factory=dict)
    area: str = Field(default='', max_length=80)
    discussion_status: Literal['general','proposal','illustrative','pilot','operational','unsure'] = 'proposal'
    organisation_or_unit: str = Field(default='', max_length=240)
    responsibilities: str = Field(default='', max_length=240)
    technical_object: str = Field(default='', max_length=240)
    object_version: str = Field(default='', max_length=100)
    intended_environment: str = Field(default='', max_length=240)
    component_scope: Literal['component','system','model','tool','concept','unsure'] = 'unsure'
    likert_enabled: bool = False
    scenario_id: str | None = Field(default=None, max_length=100)
    use_case_fields: dict[str,str] = Field(default_factory=dict)


class IndicatorAnswer(Strict):
    text: str = Field(default='', max_length=2000)
    control: Literal['answer', 'skip', 'unsure', 'decline'] = 'answer'


class IndicatorReview(Strict):
    choice: Literal['endorse', 'select', 'unsure', 'decline']
    revision: int = Field(ge=0)
    statement_id: str | None = Field(default=None, max_length=100)
    explanation: str = Field(default='', max_length=600)


class IndicatorNext(Strict):
    indicator_id: str = Field(max_length=100)


class IndicatorEdit(Strict):
    event_id: str = Field(max_length=100)
    mode: Literal['answer', 'interpretation'] = 'answer'


ACTION_DATA = {
    'chat_message': ChatMessage,
    'chat_feedback': ChatFeedback,
    'chat_question_feedback': ChatQuestionFeedback,
    'chat_assessment_retry': ChatAssessmentRetry,
    'start_assessment': AssessmentStart, 'indicator_scope': IndicatorScope,
    'indicator_add_information': Correction, 'indicator_information': IndicatorInformation, 'complete_assessment': Empty,
    'indicator_link': IndicatorLink, 'indicator_case': IndicatorCase,
    'select_indicators': IndicatorSelection, 'indicator_answer': IndicatorAnswer,
    'indicator_correct': Correction, 'indicator_review': IndicatorReview,
    'indicator_next': IndicatorNext, 'indicator_edit': IndicatorEdit,
    **{key: Empty for key in ('indicator_confirm', 'indicator_finish', 'indicator_suggest', 'indicator_back')},
    'set_context': Context, 'answer': Answer,
    'correct_interpretation': Correction, 'ask_information': Information,
    'select_scenario': Scenario, 'acknowledge': Exposure, 'edit_answer': EditAnswer,
    'confirm_cleaned': Preview,
    **{key: Empty for key in (
        'confirm_answer', 'finish', 'confirm_general', 'accept_scenario',
        'decline_scenario', 'start_reflection', 'confirm_final', 'back',
        'edit_context', 'provisional_estimate', 'reset', 'discard_preview',
    )},
}


class ActionRequest(Strict):
    action: str = Field(min_length=1, max_length=40)
    expected_version: int = Field(ge=0)
    # Parse JSON UUIDs explicitly; never accept arbitrary text as a retry key.
    request_id: UUID4
    data: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def parse(cls, raw):
        import json
        value = cls.model_validate_json(json.dumps(raw))
        if value.action not in ACTION_DATA:
            raise ValueError('Unknown action')
        data = ACTION_DATA[value.action].model_validate(value.data).model_dump()
        return value, data


class SnapshotRequest(Strict):
    expected_version: int = Field(ge=0)
    idempotency_key: UUID4


class SessionView(Strict):
    api_version: str = API_VERSION
    id: str
    version: int
    state: str
    stage: str
    allowed_actions: list[str]
    question: dict[str, Any] | None
    pending: dict[str, Any] | None
    respondent: dict[str, Any] | None
    scenario: dict[str, Any] | None
    scenarios: list[dict[str, Any]]
    information: list[dict[str, Any]]
    answers: list[dict[str, Any]]
    summary: dict[str, Any]
    evidence: list[dict[str, Any]]
    qualitative_assessment: dict[str, Any]
    results: dict[str, Any]
    privacy_notice: str
    indicator_assessment: dict[str, Any] = Field(default_factory=dict)
    busy_job: str | None = None
    preview: dict[str, Any] | None = None
    retry_draft: dict[str, Any] | None = None
    returned_text: str | None = None


class JobView(Strict):
    api_version: str = API_VERSION
    id: str
    session_id: str
    status: Literal['queued', 'running', 'completed', 'failed', 'cancelled']
    version: int
    error: dict[str, Any] | None = None
