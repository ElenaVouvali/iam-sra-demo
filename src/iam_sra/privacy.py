"""Mandatory local privacy screening, failing closed when resources are unavailable."""
from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache, wraps
from hashlib import sha256
import inspect
import json
import re
from .assessment import AssessmentError

BROAD_VERSION = 'privacy-1.1.0'
CANDIDATE_VERSION = 'privacy-synthetic-proportionate-1.0.0'


def proportionate_candidate_policy():
    """Explicit private synthetic scope, never an unrestricted screening switch."""
    import os
    from pathlib import Path
    selected=os.getenv('IAM_PRIVATE_SYNTHETIC_PRIVACY_POLICY','')
    if not selected:return False
    if selected!=CANDIDATE_VERSION:
        raise ValueError('Unknown private synthetic privacy policy.')
    root=Path(__file__).resolve().parents[2]
    valid=(os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL')=='1'
        and os.getenv('IAM_CHAT_ENV')=='development'
        and os.getenv('IAM_HOSTED_USAGE_MODE')=='synthetic_private'
        and Path(os.getenv('IAM_SRA_SESSION_DB','')).resolve().is_relative_to(root/'.runtime/partner-candidate')
        and Path(os.getenv('IAM_SRA_SESSION_DB','')).name=='sessions.sqlite')
    if not valid:raise ValueError('Proportionate privacy requires the isolated synthetic-private candidate runtime.')
    return True


VERSION = CANDIDATE_VERSION if proportionate_candidate_policy() else BROAD_VERSION
_screening_context = ContextVar('iam_privacy_screening_context', default=(None, frozenset()))


@contextmanager
def trusted_assessment_context(chat, *, aliases=()):
    """Reuse exact receipts and controller-owned references for one assessment.

    Only immutable IDs present in this session may bypass prose screening, and
    only in the structural fields enumerated below. Text still uses its exact
    policy-versioned screening receipt; fresh text is screened normally.
    """
    references={m.get('id') for m in getattr(chat,'messages',()) if isinstance(m.get('id'),str)}
    def add_references(values):
        if isinstance(values,(list,tuple,set)):
            references.update(x for x in values if isinstance(x,str))
    for message in getattr(chat,'messages',()):
        add_references(message.get('source_ids',[]))
        add_references(message.get('information_exposure_ids',[]))
    for exposure in getattr(chat,'exposures',()):
        if isinstance(exposure,dict):
            if isinstance(exposure.get('id'),str):references.add(exposure['id'])
            add_references(exposure.get('source_ids',[]))
    references.update(x for x in aliases if isinstance(x,str))
    token=_screening_context.set((getattr(chat,'_screening_receipts',None),frozenset(references)))
    try:
        yield
    finally:
        _screening_context.reset(token)


def screening_enabled():
    # Compatibility accessor for exports; no environment or per-case bypass.
    return True
NOTICE = ('Do not enter names, private addresses, contact details, '
          'credentials, bank details or identifiable medical information. Use general descriptions.')
UNAVAILABLE = ('Local privacy screening is unavailable. Run scripts/setup-privacy.sh and restart the UI. '
               'No answer has been sent to the model or added to the assessment.')


class PrivacyError(AssessmentError):
    def __init__(self, message, *, preview=None, unavailable=False, entity_types=(), findings=(), boundary=None):
        super().__init__(message, code='privacy_unavailable' if unavailable else 'privacy')
        self.entity_types = tuple(sorted(set(entity_types)))
        self.preview = preview  # Cleaned text only; never the original or an offset mapping.
        self.boundary = boundary if boundary in {'model_output','assessment_record'} else None
        # Safe detector metadata only; never include the detected text or offsets.
        self.findings = tuple({k:v for k,v in row.items() if k in {'field_path','entity_type','recognizer','confidence'}} for row in findings)


@dataclass(frozen=True)
class Finding:
    entity_type: str
    start: int
    end: int
    score: float = 1.0
    recognizer: str = 'local_context_pattern'


# Context is required: plain four-digit numbers, altitude and flight counts are safe.
PATTERNS = {
    'AUTH_SECRET': r'\b(?:password|passphrase|passwd|PIN|one[- ]time (?:code|password)|OTP|API[ _-]?key|access[ _-]?token|auth(?:entication)?[ _-]?(?:secret|token)|secret[ _-]?key)\s*["\']?\s*(?:is\b|was\b|[:=])\s*["\']?[^\s,;"\'}]{3,}',
    'CONTEXTUAL_PIN': r'\bPIN\s*(?:(?:is|[:=])\s*)?\d{4,8}\b',
    'AUTH_SECRET_BLOCK': r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\b(?:ghp_|github_pat_|sk-proj-)[A-Za-z0-9_\-]{12,}|\bBearer\s+[A-Za-z0-9_.\-]{12,}',
    'FINANCIAL_DETAIL': r'\b(?:bank account|account number|card number|credit card|debit card|IBAN|routing number|sort code|CVV|CVC)\s*["\']?\s*(?:is\b|[:=])\s*["\']?(?:\d[\d .-]{2,}|[A-Z]{2}\d{2}[A-Z0-9 .-]{8,})',
    # Street markers + house numbers; bounded local supplements, not a language model.
    'PRIVATE_ADDRESS': (
        r"\b\d{1,5}\s+(?:[^\W\d_]+(?:[.'-][^\W\d_]+)*\s+){1,4}(?:street|road|avenue|lane|drive|close|way|boulevard|st\.?|rd\.?)\b"
        r"|\b(?:[^\W\d_]+(?:[.'-][^\W\d_]+)*\s+){1,4}(?:street|road|avenue|lane|drive|boulevard|st\.?|rd\.?)\s*,?\s*\d{1,5}\b"
        r"|\b\d{1,5}\s+(?:calle|rua|via|οδός|οδος)\s+(?:[^\W\d_]+[ .'-]*){1,4}\b"
        r"|\b(?:calle|carrer|avenida|avda\.?|paseo|rua|travessa|estrada|praça|praca|via|viale|piazza|corso|vicolo|οδός|οδος|λεωφόρος|λεωφορος)"
        r"\s+(?:[^\W\d_]+[ .'-]*){1,5},?\s*\d{1,5}\b"
        r"|\b[Α-Ωα-ωΆ-ώ]+(?:ίων|ιων|ους|ού|ου|ας|ης)\s+\d{1,4}\b"
        r"|\b(?:my|home|private) address\s*(?:is|[:=])\s*[^\n.;]+"
    ),
    # Narrow first-person locality-plus-precise-address wording; city-only
    # answers and ordinary technical quantities are not matched.
    'PRIVATE_ADDRESS_DETAIL': r'\bI\s+(?:live|stay)\s+in\b[^.\n]{1,80}?\bmore\s+specifically\s+(?:[^\W\d_]+[ -]*){1,4}\d{1,5}\b',
    'PRIVATE_ADDRESS_UNIT': r"\b(?:apartment|apt\.?|flat|unit|piso|puerta|andar|interno|διαμέρισμα)\s*[:#-]?\s*\d{1,4}[a-z]?\b",
    'PRIVATE_ADDRESS_POSTCODE': r"\b(?:postcode|postal code|código postal|codigo postal|codice postale|código-postal|ταχυδρομικός κώδικας|τκ|cap)\s*[:=]?\s*\d{3,5}(?:[ -]\d{2,4})?\b",

    'IDENTIFIABLE_MEDICAL': r'\b(?:patient (?:ID|number|name)|medical record (?:ID|number)|NHS number|diagnosed patient)\s*(?:is\b|[:=])\s*[^\n.;]+',
    'CONTACT_PHONE': r'\b(?:call|phone|telephone|mobile|tel)\s*(?:me\s*)?(?:at\s*)?(?:(?:is|[:=])\s*)?\+?\d(?:[ ().-]*\d){9,14}\b',
    'CONTACT_EMAIL': r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b',
    # A narrow self-identification cue catches first names even when the NER
    # model would not recognise a single-token name in otherwise ordinary text.
    'SELF_IDENTIFICATION_NAME': r'\bmy\s+name\s+is\s+[A-Z][\w\'-]{1,30}\b',
}
BLOCK = {'CONTEXTUAL_PIN', 'AUTH_SECRET', 'AUTH_SECRET_BLOCK', 'FINANCIAL_DETAIL', 'CREDIT_CARD',
         'IBAN_CODE', 'US_BANK_NUMBER', 'CRYPTO', 'IDENTIFIABLE_MEDICAL'}
ENTITIES = ['PERSON', 'EMAIL_ADDRESS', 'PHONE_NUMBER', 'CREDIT_CARD', 'IBAN_CODE', 'US_BANK_NUMBER', 'CRYPTO']


def contextual_findings(text):
    found=[]
    for kind,pattern in PATTERNS.items():
        for m in re.finditer(pattern,text,re.I):
            end=m.end()
            if kind=='PRIVATE_ADDRESS':
                # Mask adjacent unit/postcode details only after a detected street
                # address. Bare years/flight counts elsewhere remain untouched.
                tail=re.match(r"(?:\s*,?\s*(?:(?:apartment|apt\.?|flat|unit|piso|puerta|andar|interno|διαμέρισμα)\s*[:#-]?\s*\d{1,4}[a-z]?|\d{4,5}(?:[- ]\d{2,3})?)){0,3}",text[end:],re.I)
                if tail:end+=tail.end()
            found.append(Finding(kind,m.start(),end))
    return found


def screened_text_receipt(text):
    """Opaque receipt for one exact successfully screened text under this policy."""
    return VERSION+':'+sha256(text.encode('utf-8')).hexdigest()


def register_screened_text(session, text):
    """Store a successful exact-text receipt on one in-memory chat session."""
    chat=session if getattr(session,'is_fn_chat_session',False) else getattr(session,'chat',None)
    receipts=getattr(chat,'_screening_receipts',None)
    if isinstance(text,str) and isinstance(receipts,set) and len(receipts)<4096:
        receipts.add(screened_text_receipt(text))


@lru_cache(maxsize=1)
def detector():
    """Require locally installed English NLP; never auto-download at runtime."""
    try:
        import spacy
        from importlib.metadata import version
        if version('presidio-analyzer') != '2.2.360' or version('spacy') != '3.8.7' or version('en-core-web-sm') != '3.8.0':
            raise RuntimeError('Privacy resource version mismatch')
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        if not spacy.util.is_package('en_core_web_sm'):
            raise RuntimeError('NLP package missing')
        engine = NlpEngineProvider(nlp_configuration={'nlp_engine_name':'spacy',
            'models':[{'lang_code':'en', 'model_name':'en_core_web_sm'}]}).create_engine()
        analyzer = AnalyzerEngine(nlp_engine=engine, supported_languages=['en'])
        for kind, pattern in PATTERNS.items():
            analyzer.registry.add_recognizer(PatternRecognizer(supported_entity=kind,
                patterns=[Pattern(name=kind, regex=pattern, score=0.9)], supported_language='en'))
        return analyzer
    except Exception:
        raise PrivacyError(UNAVAILABLE, unavailable=True) from None


def screen(text):
    if not isinstance(text, str): raise PrivacyError('Use a plain text answer.')
    if proportionate_candidate_policy():
        return screen_private_synthetic(text)
    try:
        # Presidio is required even when the contextual layer finds nothing.
        presidio = detector().analyze(text=text, language='en', entities=ENTITIES + list(PATTERNS), score_threshold=0.55)
        found = [Finding(x.entity_type,x.start,x.end,float(getattr(x,'score',0.0)),
            str((getattr(x,'recognition_metadata',None) or {}).get('recognizer_name') or 'Presidio')) for x in presidio]
        found = list(found) + contextual_findings(text)
    except PrivacyError: raise
    except Exception: raise PrivacyError(UNAVAILABLE, unavailable=True) from None
    from .settings import CONCERNS
    thematic_labels = {v['label'].casefold() for v in CONCERNS.values()}
    # Presidio mislabels the transport noun in common phrases such as “van
    # trips” as a PERSON. Keep the exemption local to that exact noun/context;
    # names and other surrounding text remain screened normally.
    def benign_person(f):
        if f.entity_type!='PERSON':return False
        context=text[max(0,f.start-32):min(len(text),f.end+16)]
        token=text[f.start:f.end].strip().casefold()
        # The pinned NER can tag sentence-initial "Bird" as a person's name
        # in the noun phrase "Bird disturbance". Exempt only this ecological
        # compound; a standalone Bird or a name in other context remains screened.
        ecological_bird_compound=(token=='bird' and f.start==0 and
            re.match(r'\s+(?:disturbance|habitat|nesting|population|activity)\b',text[f.end:],re.I))
        redacted_email_instruction=(token=='email' and f.start==0 and
            re.match(r'\s+me\s+at\s+\[private detail removed\]',text[f.end:],re.I))
        if ecological_bird_compound or redacted_email_instruction:return True
        return bool(re.search(r'\b(?:replace|avoid|reduce|substitute)\s+(?:the\s+)?van\s+(?:trips?|journeys?)\b',context,re.I))
    found = [f for f in found if 0 <= f.start < f.end <= len(text)
        and not (f.entity_type == 'PERSON' and (text[f.start:f.end].strip().casefold() in thematic_labels
            or re.fullmatch(r'(?:R|B)\d+_\d+(?:\.p\d+)?', text[f.start:f.end].strip())
            or re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',text[f.start:f.end].strip(' \t\r\n.'),re.I)) or benign_person(f))]
    if any(f.entity_type in BLOCK for f in found):
        raise PrivacyError('Remove credentials, financial details or identifiable medical details and resubmit using general descriptions.', entity_types=[f.entity_type for f in found], findings=[{'entity_type':f.entity_type,'recognizer':f.recognizer,'confidence':round(float(f.score),3)} for f in found])
    if found:
        if '[private detail removed]' in text:
            raise PrivacyError('Please write a new general description without private details.')
        # Merge overlapping findings. No raw-to-masked map survives this call.
        spans = []
        for f in sorted(found, key=lambda f:(f.start, -f.end)):
            if spans and f.start <= spans[-1][1]: spans[-1] = (spans[-1][0], max(spans[-1][1], f.end))
            else: spans.append((f.start, f.end))
        cleaned = text
        for start, end in reversed(spans): cleaned = cleaned[:start] + '[private detail removed]' + cleaned[end:]
        # Do not offer a preview unless it passes screening itself.
        try:
            require_clean(cleaned)
        except PrivacyError:
            raise PrivacyError('Remove names, private addresses and contact details, then resubmit using general descriptions.') from None
        raise PrivacyError('Private details were detected. Confirm the cleaned version or write a general description.', preview=cleaned, entity_types=[f.entity_type for f in found], findings=[{'entity_type':f.entity_type,'recognizer':f.recognizer,'confidence':round(float(f.score),3)} for f in found])
    return text


def require_clean(text):
    return screen(text)


@lru_cache(maxsize=1)
def reviewed_bibliographic_values():
    from .settings import ROOT
    registry = json.loads((ROOT/'references/source-register.json').read_text())
    from .settings import CONCERNS
    from .readiness_grounding import SourceExtraction, SourceReview
    values = [str(row[key]) for row in registry['sources']
        for key in ('document','local_path','sha256') if key in row]
    values += registry.get('privacy_reviewed_citation_locations', [])
    values += registry.get('privacy_reviewed_presentation_labels', [])
    values += [section for row in registry['sources'] for section in row.get('reviewed_sections', [])]
    # These version strings are fixed bibliographic metadata for the curated
    # local corpus, not respondent prose; whitelist the exact registered values.
    try:
        corpus=json.loads((ROOT/'configs/readiness_corpus.json').read_text())
        values += [row['source_version'] for row in corpus.get('passages',[]) if isinstance(row.get('source_version'),str)]
    except (OSError,ValueError,TypeError):
        pass
    values += [topic['label'] for topic in CONCERNS.values()]
    def schema_titles(node):
        if isinstance(node, dict):
            if isinstance(node.get('title'), str): values.append(node['title'])
            for child in node.values(): schema_titles(child)
        elif isinstance(node, list):
            for child in node: schema_titles(child)
    from .baseline import BaselineExtraction, BaselineReview, CanonicalExtraction, CanonicalReview
    for model in (SourceExtraction, SourceReview, BaselineExtraction, BaselineReview, CanonicalExtraction, CanonicalReview): schema_titles(model.model_json_schema())
    # Only exact controlled display values are reviewed metadata; custom city,
    # function and answer strings still pass through the mandatory detector.
    from .settings import config
    from .llm_client import BACKEND
    values += [BACKEND, 'iam-baseline-1.0.0','iam-baseline-2.0.0','iam-baseline-2.1.0','iam-baseline-2.2.0','iam-baseline-2.3.0','iam-baseline-2.3.1','baseline-handoff-1.0.0'] + config('baseline')['sources']
    for bank in ('perspectives','stakeholders','cities','familiarity','dimensions','sectors'):
        values += list(config('baseline').get(bank,{}).values())
    taxonomy=config('baseline').get('stakeholder_taxonomy',{})
    for row in taxonomy.get('categories',[]):
        values += [row['canonical_wording'],row['source_section']]
    if taxonomy:values.append(taxonomy['source_reference'])
    # Exact application-curated workbook locators are bibliographic metadata.
    # The detector misclassifies cell coordinates as PERSON; respondent text
    # and arbitrary values in source/locator fields are still screened.
    if (ROOT/'configs/conversation.json').is_file():
        conversation=config('conversation')
        values += list(conversation['source_locators'].values())
        values += [q['source_locator'] for q in conversation['scenario_questions']]
        values += [conversation['schema_version'],conversation['version'],conversation['planner_version']]
        values += conversation.get('scoring_source_locators',[])
        # The real detector flags the fixed GA scenario identifiers as PERSON.
        # These exact application identifiers cannot contain respondent text.
        from .conversation_sources import GRANT_SCENARIO_IDS,GRANT_ROUTE_LABELS
        values += list(GRANT_SCENARIO_IDS)+[i+'_facts' for i in GRANT_SCENARIO_IDS]
        values += list(GRANT_ROUTE_LABELS)
        values += ['eval/conversation_meeting_cases_v2.json']
        values += ['p.5; hypothetical changes pp.8–9','C/D/H/I8,15,16; relevant comments']
        values += [f'SRA IAM indicators!D/H/I{row}' for row in (3,4,6,8,10,14,15,16)]
        values += [f'SRA IAM indicators!{col}{row}' for row in (3,4,6,8,10,14,15,16) for col in 'DHI']
    values += [row['cells'] for row in config('readiness_levels')['crl']]
    # Exact application schema identifier, not a respondent-supplied metadata exception.
    values += ['iam-sra-provisional-questionnaire-0.2.0']
    return frozenset(values)


@lru_cache(maxsize=1)
def reviewed_interview_messages():
    """Exact controller-owned FN review text; never a free-text pattern."""
    from .fn_interview import specification
    return frozenset(
        review['question'].format(level=level)+'\n\n'+
        '\n'.join(f'{letter}. {label}' for letter,label in zip('ABCDE',review['choices']))
        for review in specification()['review'].values() for level in range(1,10)
    )


def broad_city_preview(text):
    """Extract a literal broad area from a numbered-address city response.

    Caller must screen the full original first. The returned city is screened
    again, and needs the existing explicit cleaned-preview confirmation.
    """
    forms = (
        r"[^,\n]{1,120}\d{1,5}[A-Za-z]?\s*,\s*(?P<city>[^\W\d_][^\d@,\n]{0,79})",
        r"I\s+(?:live|stay)\s+in\s+(?P<city>[^,\d@\n]{1,80}?)\s+and\s+more\s+specifically\s+[^\n]{1,120}\d{1,5}[A-Za-z]?",
    )
    for pattern in forms:
        match=re.fullmatch(pattern,text.strip(),re.I)
        if match:
            candidate=match['city'].strip(' .')
            return require_clean(candidate) if candidate else None
    return None


def require_safe_data(value, *, screening_receipts=None):
    """Batch strings through the local NLP engine; no content-result cache."""
    scoped_receipts, scoped_references = _screening_context.get()
    if screening_receipts is None:
        screening_receipts = scoped_receipts
    trusted_references=scoped_references
    strings = []
    def collect(item,path='root'):
        if hasattr(item, 'model_dump'): item = item.model_dump()
        if isinstance(item, str):
            # Model envelopes carry JSON as a string. Screen its semantic fields,
            # not punctuation/field labels as if they were citizen prose.
            if item.lstrip().startswith(('{','[')):
                try: decoded = json.loads(item)
                except (ValueError, RecursionError): decoded = None
                if isinstance(decoded, (dict, list)):
                    collect(decoded,path)
                    return
            # Source/code SHA-256 values and the Git commit in application-generated
            # provenance map are opaque integrity metadata. NLP models can
            # misread long hex strings as names; only this exact structural
            # location and encoding is exempt. User/model text and hashes in
            # every other field are still screened.
            generated_digest = (
                ((path.startswith('root.provenance.file_sha256.')
                  or path == 'root.provenance.code_snapshot_sha256')
                 and re.fullmatch(r'[a-f0-9]{64}', item) is not None)
                or (path == 'root.provenance.code_commit'
                    and re.fullmatch(r'[a-f0-9]{40}', item) is not None)
            )
            # Generated scoring claim IDs (C1, C2, ...) are references, not names.
            # The real detector flags C3. Exempt only this bounded ID syntax in
            # reference fields; text, quotations and arbitrary field values stay screened.
            generated_claim_reference=(re.fullmatch(r'C[1-9]\d{0,2}',item) is not None and (
                path.endswith('.claim_id') or
                re.search(r'\.(?:criteria\[\d+\]|judgement)\.evidence_ids\[\d+\]$',path) is not None))
            # NLP can tag a substring of a generated UUID as PERSON, making
            # otherwise identical model calls fail randomly at audit retention.
            generated_request_id=(path.endswith('.request_id') and
                re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',item) is not None)
            # Privacy-cleaning preview IDs are server-generated token_hex(24)
            # values, not participant text or authorization credentials. Exempt
            # only the request field and exact encoding; the same value in a
            # message is still screened.
            generated_preview_id=(path == 'root.preview_id' and
                re.fullmatch(r'[0-9a-f]{48}',item) is not None)
            # Public controller/transport session IDs can suffer the same
            # substring PERSON false positive. Only known generated record
            # locations are metadata; UUIDs in answers or nested user JSON
            # still go through the detector. These IDs are not owner credentials.
            session_id_path = path in {
                'root.id', 'root.session_id', 'root.baseline.session_id', 'root.scenario.session_id',
                'root.handoff.baseline_session_id', 'root.baseline.handoff.baseline_session_id',
                'root.baseline_handoff.baseline_session_id',
            } or re.fullmatch(r'root\.superseded_scenarios\[\d+\]\.session\.session_id', path) is not None
            generated_session_id = session_id_path and re.fullmatch(
                r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', item) is not None
            # The pinned vLLM envelope also has an opaque public completion ID.
            # Its hexadecimal suffix sometimes triggers PERSON; it carries no
            # respondent prose or ownership credential.
            generated_completion_id = path == 'root.id' and re.fullmatch(r'chatcmpl-[0-9a-f]{32}', item) is not None
            # V4's controller-resolved cell addresses (e.g. G63) are fixed source
            # coordinates. The installed NLP model tags G63 as PERSON. Exempt
            # only the bounded coordinate syntax in actual source-reference fields;
            # quotations, explanations, arbitrary source values and respondent prose
            # remain screened. Membership is validated against the pinned bank.
            readiness_cell_reference = (
                (path.endswith('.source.cell') or path.endswith('.criterion_source.cell') or path.endswith('.review_source.status_cell')
                 or path.endswith('.review_source.comment_cell'))
                and re.fullmatch(r'[A-I](?:[2-9]|[1-9][0-9]|1[0-2][0-9]|13[0-6])', item) is not None
            )
            readiness_review_reference = (path.endswith('.review_row_id') and re.fullmatch(
                r'indicator-(?:0[1-9]|1[0-5])-level-[1-9]', item) is not None)
            # The pinned NLP model tags indicator-01-crl as PERSON. Only the
            # 45 validated questionnaire module IDs in their structural reference
            # fields are metadata; answers, quotations and arbitrary values in
            # these fields still require screening.
            questionnaire_module_reference = (
                (path.endswith('.module_id') or path.endswith('.anchor_context_module_id'))
                and re.fullmatch(r'indicator-(?:0[1-9]|1[0-5])-(?:crl|orl|trl)', item) is not None
            )
            chat_schema_reference = (item in {'iam-sra-chat-1.0.0', 'iam-sra-chat-1.1.0', 'iam-sra-chat-1.2.0', 'iam-sra-chat-2.0.0'} and path in {
                'root.mode','root.schema_version','root.chat.mode','root.conversation.mode','root.conversation.schema_version'})
            # This exact assessment handoff marker is emitted by the controller
            # into the message-act field. The pinned NLP model can tag the
            # machine label as PERSON. It is not respondent content; keep the
            # exemption out of message text and all other fields.
            generated_handoff_act = (re.fullmatch(r'root\.(?:chat\.messages|user\.(?:transcript|dialogue))\[\d+\]\.act', path) is not None
                and item == 'assessment_handoff')
            # The research serializer generates these exact version fields.
            # Ordinary answer text and other values stay screened.
            research_schema_reference = (path, item) in {
                ('root.schema_version', 'iam-sraa-research-1.0.0'),
                ('root.schema_version', 'iam-shareable-knowledge-1'),
                ('root.scoring_policy_version', 'iam-sraa-scoring-1.0.0'),
                ('root.scoring_policy_version', 'fn-profile-independent-anchor-origin-2.0.0'),
                ('root.scoring_policy_version', 'legacy_unversioned'),
                ('root.scoring_policy_version', 'not_scored'),
            }
            # Fixed server-owned trace schema identifier. The NLP model tags
            # its spelling as PERSON; prose containing it still gets screened.
            trace_schema_reference = (path == 'root.trace_schema' and
                item in {'iam-sra-chat-decision-trace-1.0.0','iam-sra-chat-decision-trace-2.0.0'})
            # The detector tags e.g. organisational-4 as a person. These 36
            # bounded machine IDs are validated against the registered scales
            # by the controller/scorer. Never exempt quotations or answer data.
            anchor_base=r'root(?:\.(?:chat|conversation|user))?'
            generated_fn_anchor_reference=(re.fullmatch(r'(?:citizen_short|citizen_extended|organisational|technical)-[1-9]',item) is not None
                and any(re.fullmatch(pattern,path) for pattern in (
                    anchor_base+r'(?:\.messages\[\d+\])?\.scale\.anchors\[\d+\]\.id',
                    anchor_base+r'\.anchors\[\d+\]\.id',
                    anchor_base+r'\.(?:(?:initial_results\[\d+\]\.)?suggestion|initial_suggestion)\.(?:anchor\.id|anchor_id|alternative_anchor_id)',
                    # The explicitly labelled, unvalidated estimate is only
                    # constructed after its ID has been matched to this exact
                    # registered scale. Its machine ID is not participant prose.
                    anchor_base+r'\.suggestion\.model_estimate\.anchor_id',
                    r'root(?:\.choices\[\d+\]\.message\.content)?\.(?:selected_anchor_id|alternative_anchor_id)',
                    r'root\.assessment\.(?:selected_anchor_id|closest_alternative_anchor_id|candidate_anchor_ids\[\d+\])',
                )))
            # In the complete A–E prompt, the NLP model reads a choice label as
            # a name. Only the exact fixed prompt for a valid profile/level in
            # server message locations is metadata. Any alteration or appended
            # personal data still goes through the mandatory detector.
            generated_fn_review_message=(
                (path=='root.text' or re.fullmatch(r'root(?:\.(?:chat|conversation))?\.messages\[\d+\]\.text',path) is not None)
                and item in reviewed_interview_messages())
            # Server-owned FN message provenance is not participant prose. The
            # pinned PERSON recognizer flags this exact label; keep the exception
            # limited to source.wording metadata and this fixed value.
            generated_fn_wording_reference=(
                re.fullmatch(r'root(?:\.conversation)?\.messages\[\d+\]\.source\.wording',path) is not None
                and item=='Qwen proposed; FN harness validated')
            # Controller-generated chat message IDs use m<N>. The NLP model
            # tags some values (for example m16) as PERSON. Exempt only this
            # narrow syntax in application-owned reference fields; respondent
            # prose containing the same token remains screened.
            chat_reference_container = (
                path.startswith(('root.chat.','root.conversation.','root.assessment.'))
                or re.fullmatch(r'root\.conversation\[\d+\]\.(?:id|in_reply_to)',path) is not None
                or re.match(r'root(?:\.user)?\.(?:turns|originals|original_context|answered_questions|citations)\[\d+\]\.',path) is not None
                or re.fullmatch(r'root(?:\.user)?\.(?:current_answer_id|priority_evidence_id|(?:evidence_ids|omitted_context_ids)\[\d+\])',path) is not None
                # FN stage-ledger evidence references are assembled by the
                # controller for the model prompt, not copied from respondent
                # prose. Keep the exemption to these exact prompt fields.
                or re.fullmatch(r'root\.user\.fn\.stage_ledger\[\d+\]\.goals\[\d+\]\.evidence_ids\[\d+\]',path) is not None
                # Same bounded controller IDs in FN annotations and the
                # decoded vLLM response. Quotes/answers are never exempted;
                # the client separately checks IDs against active originals.
                or re.fullmatch(r'root(?:\.choices\[\d+\]\.message\.content)?\.interpretation\.coverage\[\d+\]\.evidence_id',path) is not None
                or re.fullmatch(r'root(?:\.choices\[\d+\]\.message\.content)?\.citations\[\d+\]\.evidence_id',path) is not None
                or re.fullmatch(r'root\.coverage\[\d+\]\.evidence_id',path) is not None
                # Research export copies the already validated profile result.
                # Only its bounded controller evidence-reference arrays qualify.
                or re.fullmatch(r'root\.profile_assessment\.(?:considered|supporting)_evidence_ids\[\d+\]',path) is not None
                or re.fullmatch(r'root\.fn_coverage\.stages\[\d+\]\.goals\[\d+\]\.evidence_ids\[\d+\]',path) is not None
                or re.fullmatch(r'root\.evidence_references\[\d+\]\.id',path) is not None
                or re.fullmatch(r'root\.metrics\[\d+\]\.(?:considered|supporting)_evidence_ids\[\d+\]',path) is not None
                or re.fullmatch(r'root\.(?:profile_assessment|indicator_assessments\[\d+\])\.citations\[\d+\]\.evidence_id',path) is not None
            )
            generated_chat_message_reference = (
                re.fullmatch(r'm[1-9]\d{0,5}',item) is not None and chat_reference_container
                and re.search(r'\.(?:id|answer_id|evidence_id|supersedes|response_id|in_reply_to|message_id|last_turn_id|current_answer_id|priority_evidence_id|(?:evidence_ids|context_ids|omitted_context_ids|considered_evidence_ids|supporting_evidence_ids|respondent_evidence_ids)\[\d+\])$',path) is not None
            )
            # Assessment payloads carry original message IDs through explicit
            # structural fields. A value is exempt only when it is also in the
            # active session's controller-owned reference set. The same token
            # in prose or an arbitrary field remains subject to Presidio.
            assessment_reference_path = re.fullmatch(
                r'root(?:\.(?:user|text))?\.(?:respondent_ids\[\d+\]|transcript\[\d+\]\.(?:id|in_reply_to|supersedes|source_ids\[\d+\]|information_exposure_ids\[\d+\])|'
                r'(?:originals|dialogue|turns)\[\d+\]\.(?:id|in_reply_to|supersedes|evidence_id|information_exposure_ids\[\d+\])|'
                r'(?:messages|citations)\[\d+\]\.evidence_id|scope\[\d+\]\.evidence_ids\[\d+\]|'
                r'supplied_information\[\d+\]\.(?:id|content_id)|information_catalog\[\d+\]\.content_id|'
                r'scope_context\.scope_evidence_ids\.[A-Za-z_][A-Za-z0-9_]*\[\d+\])',path) is not None
            assessment_reference=(assessment_reference_path and item in trusted_references
                and re.fullmatch(r'(?:m[1-9]\d{0,5}|x[1-9]\d{0,5}|evidence-[1-9]\d{0,4}|exposure-[1-9]\d{0,4}|turn-[1-9]\d{0,4}|information-[1-9]\d{0,4})',item) is not None)
            # Server-owned routing and information-exposure records refer back
            # to immutable respondent-message IDs. Exempt only their exact
            # reference fields and generated m<N> syntax; participant text and
            # arbitrary values in those fields remain screened.
            generated_request_evidence_reference = (
                re.fullmatch(r'm[1-9]\d{0,5}', item) is not None
                and re.fullmatch(
                    r'root\.(?:conversation\.(?:routing_events|information_exposures)|information_exposures|user\.supplied_information)\[\d+\]\.request_evidence_id',
                    path,
                ) is not None
            )
            # x<N> identifies controller-recorded information exposure, never a
            # participant name. Keep the exemption restricted to these structural
            # reference fields; text/quotes and arbitrary JSON remain screened.
            exposure_base=r'root(?:\.(?:chat|conversation|user))?'
            generated_exposure_reference=(re.fullmatch(r'x[1-9]\d{0,5}',item) is not None
                and any(re.fullmatch(pattern,path) for pattern in (
                    exposure_base+r'\.messages\[\d+\]\.information_exposure_ids\[\d+\]',
                    r'root\.conversation\[\d+\]\.information_exposure_ids\[\d+\]',
                    exposure_base+r'\.originals\[\d+\]\.information_exposure_ids\[\d+\]',
                    r'root\.evidence_references\[\d+\]\.information_exposure_ids\[\d+\]',
                    exposure_base+r'\.(?:information_exposures|supplied_information)\[\d+\]\.id',
                    r'root\.turns\[\d+\]\.controller_execution\.postcondition\.exposure_id',
                )))
            if item not in reviewed_bibliographic_values() and not assessment_reference and not chat_schema_reference and not generated_handoff_act and not research_schema_reference and not trace_schema_reference and not generated_chat_message_reference and not generated_request_evidence_reference and not generated_exposure_reference and not generated_digest and not generated_claim_reference and not generated_request_id and not generated_preview_id and not generated_session_id and not generated_completion_id and not readiness_cell_reference and not readiness_review_reference and not questionnaire_module_reference and not generated_fn_anchor_reference and not generated_fn_review_message and not generated_fn_wording_reference:
                strings.append((item,path))
        elif isinstance(item, dict):
            for key, val in item.items():
                # JSON schemas are generated only from trusted application
                # models; their short structural labels are not respondent
                # content. Dynamic evidence-ID enums contain only controller
                # IDs. Screen the system/user payloads and all records instead.
                if key=='schema': continue
                # Standard JSON-schema vocabulary is structure, not a person's name.
                generated_source_path = (
                    path == 'root.provenance.file_sha256'
                    and re.fullmatch(r'(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+', str(key)) is not None
                )
                if (not generated_source_path
                    and not re.fullmatch(r'[a-z][a-z0-9_]*', str(key))
                    and key not in {'$defs','$ref','properties','required','type','title','description','items','enum','anyOf','allOf','oneOf','additionalProperties','default','minLength','maxLength','minimum','maximum','minItems','maxItems'}):
                    strings.append((str(key),path+'.<key>'))
                if isinstance(val, (str, int)) and re.search(r'password|pin|token|secret|iban|card.number|account.number', str(key), re.I):
                    strings.append((str(key) + ': ' + str(val),path+'.'+str(key)))
                # Lossless FN scoring tables use explicit original_columns.
                # Screen each cell in its semantic field, so generated IDs do
                # not become prose and answer cells retain normal screening.
                columns=item.get('original_columns')
                if (key=='originals' and path in {'root','root.user'}
                        and isinstance(columns,list) and len(columns)==4
                        and all(isinstance(c,str) for c in columns)
                        and set(columns)=={'id','text','objective','information_exposure_ids'}
                        and isinstance(val,list) and all(isinstance(row,list) and len(row)==4 for row in val)):
                    for i,row in enumerate(val):
                        for field,cell in zip(columns,row):collect(cell,path+f'.originals[{i}].'+field)
                    continue
                collect(val,path+'.'+str(key))
        elif isinstance(item, (list, tuple)):
            for i,val in enumerate(item): collect(val,path+f'[{i}]')
    collect(value)
    # Session/API structures repeat identical respondent quotations in the
    # message log, evidence ledger, annotations and exports. Screen each exact
    # string once per validation call; privacy classification is text-invariant,
    # and the temporary set is discarded with this call (no content cache).
    screened=set()
    for text,path in strings:
        if text in screened:continue
        screened.add(text)
        if screening_receipts and screened_text_receipt(text) in screening_receipts:
            continue
        try: require_clean(text)
        except PrivacyError as exc:
            # An output/export/request preview cannot replace an audited structure.
            findings=[{'field_path':path,**row} for row in exc.findings]
            raise PrivacyError(UNAVAILABLE if exc.code == 'privacy_unavailable' else
                'Sensitive content was withheld. Use a new session with general descriptions; no unsafe output or download is available.',
                unavailable=exc.code == 'privacy_unavailable', entity_types=exc.entity_types, findings=findings) from None
    return value


def safe_message(exc):
    """Untrusted exception bodies never become a privacy diagnostic."""
    if isinstance(exc, PrivacyError): return str(exc)
    try: require_clean(str(exc)); return str(exc)
    except PrivacyError: return 'This step could not be completed safely. No unsafe details are displayed.'


def check_contract(session):
    if vars(session).get('privacy_contract') != VERSION:
        raise PrivacyError('This older session predates local privacy screening. Start a new session using synthetic, general descriptions. Existing files are not deleted.')


def guarded(*fields):
    """Before controller mutations, model calls, text drafts, checkpoints or audits."""
    def decorate(fn):
        signature = inspect.signature(fn)
        @wraps(fn)
        def wrapped(self, *args, **kwargs):
            check_contract(self)
            bound = signature.bind(self, *args, **kwargs)
            for field in fields:
                if field in bound.arguments:
                    if isinstance(bound.arguments[field], str): require_clean(bound.arguments[field])
                    else: require_safe_data(bound.arguments[field])
            return fn(self, *args, **kwargs)
        wrapped._privacy_fields = fields
        return wrapped
    return decorate


def screened_export(value, session=None):
    receipts=None
    if session is not None:
        check_contract(session)
        chat=session if getattr(session,'is_fn_chat_session',False) else getattr(session,'chat',None)
        receipts=getattr(chat,'_screening_receipts',None)
    require_safe_data(value,screening_receipts=receipts)
    return value


def export_guard(fn):
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        check_contract(self)
        result = fn(self, *args, **kwargs)
        if isinstance(result, dict): result['privacy_screening_enabled'] = screening_enabled()
        return screened_export(result)
    return wrapped


def safe_diagnostics(value):
    """Retain screened metadata only; never retain rejected diagnostic content."""
    try:
        require_safe_data(value)
        return value
    except PrivacyError:
        return {"details_withheld": True, "reason": "privacy_screening"}


def screen_private_synthetic(text):
    """Narrow local protection, without semantic NER or destructive rewriting.

    Deliberately not a guarantee of anonymity or permission for real participant
    data. Acronyms, institutions, medical topics and places are ordinary prose.
    """
    import os
    findings=[f for f in contextual_findings(text)
              if f.entity_type not in {'PRIVATE_ADDRESS_UNIT','PRIVATE_ADDRESS_POSTCODE'}]
    # Explicit private identifiers/health linkage and unlabelled contact/secrets.
    extra={
        'PRIVATE_IDENTIFIER':r'\b(?:confidential|private|patient|medical record|national insurance|social security)\s+(?:identifier|id|number|code|reference)\s*(?:is|[:=])\s*[^\s;,]+',
        'NAMED_HEALTH':r'\b(?:patient named|patient name is|my name is)\s+[^\n.;]{2,100}',
        'INTERNATIONAL_PHONE':r'(?<!\w)\+\d(?:[ ().-]*\d){9,14}\b',
        'CREDENTIAL':r'\b(?:sk-[A-Za-z0-9_-]{16,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,})\b',
        'IDENTIFIED_MEDICAL':r'\b(?i:patient|paziente|paciente)\s+[A-Z][a-z]+\s+[A-Z][a-z]+\b[^\n.;]{0,80}\b(?:diagnos\w*|HIV|medication|treatment|medical|condition)\b',
    }
    for kind,pattern in extra.items():
        flags=0 if kind in {'CREDENTIAL','IDENTIFIED_MEDICAL'} else re.I
        findings.extend(Finding(kind,m.start(),m.end(),1.0,'candidate_explicit_private_pattern') for m in re.finditer(pattern,text,flags))
    for match in re.finditer(r'(?<!\w)(?:\d[ -]?){12,19}(?!\w)',text):
        digits=[int(n) for n in re.sub(r'\D','',match[0])]
        if len(digits)>=13 and sum((n*2-9 if n*2>9 else n*2) if (len(digits)-i)%2==0 else n for i,n in enumerate(digits))%10==0:
            findings.append(Finding('PAYMENT_IDENTIFIER',match.start(),match.end(),1.0,'candidate_checksum_pattern'))
    for match in re.finditer(r'\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b',text):
        rearranged=match[0][4:]+match[0][:4]
        numeric=''.join(str(ord(c)-55) if c.isalpha() else c for c in rearranged)
        if int(numeric)%97==1:findings.append(Finding('FINANCIAL_DETAIL',match.start(),match.end(),1.0,'candidate_checksum_pattern'))
    for key in ('OPENAI_API_KEY','IAM_SRA_API_SECRET','IAM_CHAT_DEV_TRACE_TOKEN','IAM_SRA_SYNTHETIC_ACCESS_TOKEN'):
        secret=os.getenv(key,'')
        if len(secret)>=12 and secret in text:
            findings.append(Finding('CREDENTIAL',0,1,1.0,'configured_secret_match'))
    if findings:
        raise PrivacyError('Please describe this without contact details, private addresses, credentials or identifying patient details. This message was not sent; you can write a general description instead.',
            entity_types=[f.entity_type for f in findings],findings=[{'entity_type':f.entity_type,'recognizer':f.recognizer,'confidence':f.score} for f in findings])
    return text
