"""Conversational evidence admission composed into the existing session/controller.

Original screened messages, not unreviewed model interpretations, are evidence.
Navigation uses bounded context; reporting never claims to have read omitted text.
"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import logging
import re
import time
import httpx
from uuid import uuid4
from .assessment import AssessmentError
from .privacy import VERSION as PRIVACY_VERSION, require_safe_data
from .settings import config
from .chat_policy import (POLICY, SCHEMA, INTRODUCTION, PERSPECTIVE, ACKNOWLEDGEMENTS,
                         CITIZEN_DURATION, EASA_BASICS, EDUCATIONAL_OPTIONS, letter_options, citizen_depth_choice, educational_choice,
                         objectives, rubric, load_rubrics)
from .fn_interview import FNInterview, specification, flow_key, literal_answer

_log = logging.getLogger(__name__)

QUESTION_FEEDBACK_ACTS = frozenset({
    'question', 'authored_fallback', 'result_review', 'assessment_gap',
    'correction', 'review_addition', 'review_clarification', 'scope_clarification', 'preference',
    'natural_reply', 'summary', 'self_assessment_scale', 'perspective', 'city_validation',
    'explanation_permission',
})

_RESPONSE_REQUEST = re.compile(
    r"(?:^|[.!?]\s+)(?:please\s+)?(?:describe|explain|share|tell|say|choose|select|pick|"
    r"identify|give|provide|add|write|name|list|rank|compare|elaborate|expand|consider)\b|"
    r"\b(?:could|can|would)\s+you\b|\btell\s+me\b|\bgive\s+me\b|\blet\s+me\s+know\b|"
    r"\b(?:what|which|who|where|when|how|why)\b", re.IGNORECASE)


def _requests_response(message):
    """Recognise a response-seeking turn without an LLM call.

    Acts provide the semantic boundary; punctuation and a small set of broad
    request forms cover natural questions and instruction-shaped prompts.
    """
    text = str(message.get('text') or '').strip()
    if not text:
        return False
    greek=any('\u0370' <= char <= '\u03ff' for char in text)
    if '?' in text or ';' in text or (';' in text and greek):
        return True
    if message.get('act') == 'self_assessment_scale':
        return True
    return bool(_RESPONSE_REQUEST.search(text))


def question_feedback_eligible(message):
    """Resolve eligibility consistently for new and pre-existing messages.

    Older natural turns and summary prompts were explicitly stored as false
    before the feedback panel supported them. Re-evaluate those known prompt
    acts from their response-seeking wording instead of letting stale metadata
    hide them. Other explicit metadata remains authoritative.
    """
    if not isinstance(message, dict) or message.get('role') != 'assistant':
        return False
    explicit = message.get('question_feedback_eligible')
    act=message.get('act')
    if explicit is True:
        return True
    if act in {'question', 'authored_fallback', 'perspective', 'city_validation', 'self_assessment_scale'}:
        return True
    if act in QUESTION_FEEDBACK_ACTS:
        return _requests_response(message)
    return explicit is True


def question_feedback_number(messages, message_id):
    number = 0
    for row in messages:
        if question_feedback_eligible(row):
            number += 1
            if row.get('id') == message_id:
                return number
    return None


def question_feedback_messages(messages):
    """Return copied message metadata with canonical eligibility and numbering."""
    result=[]
    number=0
    for original in messages:
        row=deepcopy(original)
        eligible=question_feedback_eligible(row)
        row['question_feedback_eligible']=eligible
        if eligible:
            number+=1
            row['question_feedback_number']=number
        else:
            row.pop('question_feedback_number',None)
        result.append(row)
    return result


def question_feedback_records(messages, feedback):
    """Keep saved comments bound to message IDs and refresh display numbers."""
    by_id={row.get('id'):row for row in question_feedback_messages(messages)}
    result=deepcopy(feedback)
    for message_id, row in list(result.items()):
        message=by_id.get(message_id)
        if message and message.get('question_feedback_eligible'):
            row['question_number']=message['question_feedback_number']
    return result


def direct_intent(text):
    value = text.strip().lower().rstrip('.!?')
    folded=' '.join(value.split())
    if re.fullmatch(r'θα ήθελα να (?:σταματήσουμε|τελειώσουμε|ολοκληρώσουμε)(?: εδώ| τώρα)?',folded): return 'stop'
    if re.fullmatch(r'θα ήθελα να συνεχίσουμε αργότερα|μπορούμε να κάνουμε παύση',folded): return 'pause'
    if re.fullmatch(r'(?:παρακαλώ\s+)?(?:να\s+)?(?:σταματήσουμε|τελειώσουμε|ολοκληρώσουμε)(?:\s+(?:τη\s+)?(?:συνέντευξη|συζήτηση))?(?:\s+τώρα)?',folded): return 'stop'
    if re.fullmatch(r'(?:δεν\s+έχω\s+άλλο\s+χρόνο|αυτό\s+είναι\s+(?:αρκετό|όλο)|μπορούμε\s+να\s+τελειώσουμε)',folded): return 'stop'
    if re.fullmatch(r'(?:να\s+)?(?:κάνουμε\s+παύση|συνεχίσουμε\s+αργότερα|κάνω\s+διάλειμμα)',folded): return 'pause'
    if re.fullmatch(r'(?:δεν\s+θέλω|χωρίς)\s+(?:την\s+)?(?:αξιολόγηση|βαθμολογία|αποτέλεσμα)',folded): return 'decline_assessment'
    # Anchored commands prevent false withdrawal from quotations and negation.
    if re.fullmatch(r"(?:please )?(?:withdraw|withdraw my data|delete my conversation|delete this conversation)", value): return 'withdraw'
    if re.fullmatch(r"(?:i(?:'d| would) like to (?:stop|finish)(?: (?:the )?(?:interview|conversation))?(?: please)?|let(?:['’]?s) (?:stop|finish)(?: please)?|can we stop|i (?:do not|don't) want to continue)(?: now)?", value): return 'stop'
    if re.fullmatch(r"(?:please )?(?:pause|take a break|can we take a break|i need a break|i would like a break)", value): return 'pause'
    if re.fullmatch(r"(?:please )?(?:stop|finish|end|withdraw|finish for now|stop the interview|end the conversation|i want to stop|i would like to stop|i'd like to stop)(?: now| please)?", value): return 'stop'
    if re.fullmatch(r"(?:please )?(?:finish|end|stop) (?:this|this interview|this conversation|the interview|the conversation)", value): return 'stop'
    if re.fullmatch(r"(?:let(?:['’]?s)|we should|i want to|i would like to) finish here", value): return 'stop'
    if re.fullmatch(r"(?:please )?(?:skip|skip this|skip this question|next question|prefer not to answer)", value): return 'skip'
    if re.fullmatch(r"(?:please )?(?:nothing[, ]+next question|move on|let.s move on|i (?:just|already) answered(?: (?:that|this))?|you (?:already asked|keep asking)(?: (?:that|this))?|i (?:did not|didn.t) say (?:that|something like that))", value): return 'advance'
    if re.fullmatch(r"(?:please )?(?:simplify|say that more simply|use simpler words|explain the question|i don.t understand the question)", value): return 'simplify'
    if re.fullmatch(r"(?:please )?(?:change topic|change subject|talk about something else)", value): return 'topic'
    if re.fullmatch(r"(?:please )?(?:go back|back|previous question)", value): return 'back'
    if re.fullmatch(r"(?:please )?(?:show (?:me )?(?:the )?(?:readiness )?scale|explain (?:the )?methodology|can i see (?:the )?(?:readiness )?scale|can you show (?:me )?(?:the )?scale|what does (?:crl|orl|trl|srl) mean)\??", value): return 'scale'
    if re.fullmatch(r"(?:(?:please|could you|can you) )?(?:retry|try again)(?: (?:the (?:last )?answer|(?:the )?assessment|to (?:process|continue|complete) (?:the next step|this step)))?(?: because .*)?", value): return 'retry'
    if re.fullmatch(r"(?:please )?(?:show (?:me )?an example|give (?:me )?an example|show an illustrative example)", value): return 'example'
    if re.fullmatch(r"(?:please )?(?:show two ways of asking that|show two wordings)", value): return 'comparison'
    if re.fullmatch(r"(?:please )?(?:shorter conversation|keep it short)", value): return 'short'
    if re.fullmatch(r"(?:please )?(?:more detail|extended conversation)", value): return 'extended'
    return None


def _requests_finish(text):
    value=' '.join(str(text).casefold().split()).rstrip('.!?')
    if re.search(r"\b(?:i do not want to stop yet|i don't want to stop yet|i want to stop discussing|i want to stop talking about)\b",value):
        return False
    return bool(re.search(r"(?:^|[,;.!?]\s*|\bbut\s+|\bhowever\s+)(?:i am out of time|i'm out of time|i think that is enough|i think that's enough|"
        r"i do not have anything else to add|i don't have anything else to add|can we wrap up|let's finish here|"
        r"i want to finish the interview now|i would like to finish and receive my result|"
        r"i need to leave now|i have to go now|let us finish here|we can finish now)\s*$",value))


def _summary_no_change(text):
    value=' '.join(str(text).casefold().strip().split()).rstrip('.!')
    if value in {'no','nothing','nothing to add','no changes','no change',
                 'no additional facts','nothing to correct','nothing to change',
                 'nothing else','nothing else to add','no correction','no corrections',
                 'everything is fine','everything is okay','everything is ok',
                 'i have nothing to correct','i have nothing to add',
                 'i have nothing else to add','i do not have anything to add',
                 "i don't have anything to add",'i do not have any changes',
                 "i don't have any changes",
                 'i meant no changes','i mean no changes'}:
        return True
    return bool(re.fullmatch(r'(?:no[, ]+)?i (?:meant|mean) (?:that )?(?:there are )?no changes',value))


def _requests_assessment_result(text):
    """Recognise clear requests to start assessment, not review questions or evidence.

    This is deliberately limited to administrative language at the summary boundary;
    a mention of a score or level by itself is not enough to start scoring.
    """
    raw=str(text).strip()
    # Quoted phrases are commonly examples or references to earlier wording.
    if re.search(r'"|“[^”]*”|‘[^’]*’|(?<!\w)\'[^\']+\'(?!\w)',raw):
        return False
    value=' '.join(raw.casefold().split()).rstrip('.!?')
    if not value:
        return False
    # Refusals take precedence over embedded positive wording (Greek commonly
    # expresses this as "δεν θέλω να δω το αποτέλεσμα").
    if re.search(r"\b(?:i do not want|i don't want|do not give|don't give|do not show|don't show|without)\b|"
                 r"\bδεν\s+θέλω\b.{0,48}\b(?:αξιολόγηση|βαθμολογία|αποτέλεσμα|επίπεδο)\b",value):
        return False
    # A hypothetical request is not authorisation to start assessment.
    if re.match(r'^(?:if|unless|αν|εάν)\b',value) or re.search(r'\b(?:if i wanted|if i asked|if i were to|αν ήθελα|εάν ήθελα)\b',value):
        return False
    if re.search(r'(?:να\s+)?(?:δω|πάρω|έχω)\s+(?:το\s+)?(?:αποτέλεσμα|επίπεδό\s+μου|βαθμολογία μου)',value):
        return True
    if re.search(r'\b(?:can i have|get|see) (?:my )?(?:score|result|readiness level)\b|\bi would like to see my readiness level\b',value):
        return not bool(re.search(r'\b(?:why|how|explain|mean|meaning)\b',value))

    # Requests to understand or challenge an existing judgment belong to review.
    if re.search(r'\b(?:why|how|explain|mean|meaning|which answers?|what did i say|what contributed|what supports?|why not|how did you)\b',value):
        return False

    # Do not let a request phrase override a refusal or a substantive correction.
    explicit_no_corrections=bool(re.search(r'\bno corrections?\b',value))
    if not explicit_no_corrections and re.search(r'\b(?:actually|i meant|i mean|to correct|correction|instead|should say|that is wrong|that\x27s wrong)\b',value):
        return False

    target=r'(?:(?:my|the)\s+)?(?:(?:readiness\s+)?score|result|readiness\s+level|(?:my\s+)?(?:crl|orl|trl))'
    request_patterns=(
        rf'(?:nothing[, ]+)?(?:just\s+)?(?:please\s+)?(?:give|show|tell me|share)\s+(?:me\s+)?{target}(?:\s+(?:now|please))?',
        rf'(?:can|could)\s+you\s+(?:please\s+)?(?:give|show|tell me|share)\s+(?:me\s+)?{target}(?:\s+(?:now|please))?',
        rf'(?:can|could)\s+i\s+(?:please\s+)?(?:see|get|have)\s+{target}(?:\s+(?:now|please))?',
        rf'i\s+(?:just\s+)?(?:want|need)\s+{target}(?:\s+(?:now|please))?',
        rf'i(?:\s+(?:would|should)|[\'’]d)\s+like\s+to\s+(?:get|see|have|receive|know)\s+{target}(?:\s+(?:now|please))?',
        rf'(?:what is|what\x27s)\s+{target}',
        rf'no corrections[, ]+(?:please[, ]+)?(?:continue|go ahead)\s+to\s+(?:the\s+)?(?:assessment|result|score)',
        rf'(?:no corrections[, ]+)?please continue to (?:the\s+)?(?:assessment|result|score)',
    )
    if any(re.fullmatch(pattern,value) for pattern in request_patterns):
        return True
    # A substantive final answer may also contain an administrative request.
    return bool(re.search(r'\b(?:can i have|get|see) (?:my )?(?:score|result|readiness level)\b|'
                          r'\bi would like to see my readiness level\b',value))


def _declines_assessment(text):
    value=' '.join(str(text).casefold().strip().split()).rstrip('.!?')
    english=bool(re.fullmatch(
        r"(?:please )?(?:finish|end|stop)(?: here| now)? without (?:(?:the|an?) )?(?:assessment|score|result)|"
        r"i (?:do not|don't) want (?:the )?(?:assessment|score|result)|"
        r"no (?:automatic )?(?:assessment|score|result)(?: please)?|"
        r"continue without (?:the )?(?:assessment|score|result)",value))
    greek=bool(re.fullmatch(r"(?:δεν θέλω(?: να (?:δω|πάρω|έχω))?|χωρίς)\s+(?:(?:το|την)\s+)?(?:αξιολόγηση|βαθμολογία|αποτέλεσμα|επίπεδό μου)",value))
    return english or greek


def participant_review_intent(text):
    """Only final-review administration; never ordinary interview routing."""
    value=text.strip().casefold()
    quoted=bool(re.search(r'"[^"\n]*"|“[^”]*”|‘[^’]*’|(?<!\w)\'[^\'\n]+\'(?!\w)',text))
    conditional=bool(re.search(r'\b(?:if|unless|assuming|provided that)\b|\b(?:αν|εάν|υπό την προϋπόθεση)\b',value))
    negated_agreement=bool(re.search(r"\b(?:i do not|i don't|never|cannot|can't|should not|shouldn't|would not|wouldn't)\b.{0,60}\b(?:agree|accept|same level|right|reflect)\b|"
        r'\b(?:δεν\s+συμφωνώ|μην\s+υποθέτετε\s+ότι\s+συμφωνώ|δεν\s+θέλω\s+να\s+υποθέσετε\s+ότι\s+συμφωνώ)\b',value))
    if (re.search(r'\b(?:i agree|that sounds right|this reflects my situation|i accept that assessment|i would choose the same level|looks right|that fits me)\b',value)
            and not quoted and not conditional and not negated_agreement
            and not re.search(r'\b(?:but|however|although|not sure|maybe|might|could|if|unless|i disagree|too high|too low)\b',value)):
        return {'kind':'agreed'}
    if (re.search(r'\b(?:συμφωνώ|με εκφράζει|μου φαίνεται σωστό)\b',value)
            and not quoted and not conditional and not negated_agreement
            and not re.search(r'\b(?:αλλά|όμως|ίσως|μπορεί|δεν είμαι σίγουρ)\b',value)):
        return {'kind':'agreed'}
    greek_level=re.search(r'\b(?:θα\s+)?(?:επέλεγα|έλεγα|διάλεγα|επιλέγω|προτιμώ)\s+(?:το\s+)?(?:επίπεδο\s*)?([1-9])\b|\b(?:το\s+)?επίπεδό\s+μου\s+είναι\s+([1-9])\b',value)
    greek_reason=re.search(r'\b(?:γιατί|επειδή|καθώς)\s+(.+)',text,re.I)
    if re.search(r'\b(?:διαφωνώ|πολύ υψηλό|πολύ χαμηλό)\b',value) or greek_level:
        levels=[int(n) for n in re.findall(r'(?:επίπεδο\s*)?([1-9])',value)]
        if greek_level:
            selected=next((group for group in greek_level.groups() if group),None)
            if selected and int(selected) not in levels:levels.append(int(selected))
        if greek_reason:
            return {'kind':'rejected','levels':levels,'reason':greek_reason[1].strip()}
        return {'kind':'rejected','levels':levels}
    if re.search(r'(?:δεν είμαι σίγουρ(?:η|ος|οι|ες)?|δεν ξέρω|ίσως|αβέβαι)',value):
        return {'kind':'uncertain','levels':[]}
    numbers=[int(n) for n in re.findall(r'\blevel\s+([1-9])\b',value)]
    scale_request=bool(re.search(r'\b(?:show|give|display|see|read)\b.{0,30}\b(?:the |readiness )?scale\b',value)
        or re.search(r'\b(?:what is|explain) (?:the )?scale\b|\b(?:choose|pick) my own level\b',value))
    if scale_request:return {'kind':'scale'}
    definition=re.search(r'\b(?:what (?:does|is)|explain|describe|meaning of)\s+(?:readiness\s+)?level\s+([1-9])\b',value)
    if definition:return {'kind':'definition','level':int(definition[1])}
    if re.search(r"\b(?:disagree|do not think|don't think|does not describe|doesn't describe|did not demonstrate|too high|too low|my level is higher|my level is lower)\b",value):
        levels=numbers or [int(n) for n in re.findall(r'\b(?:level\s*)?([1-9])\b',value)]
        return {'kind':'rejected','levels':levels}
    if re.search(r'\b(?:between|maybe|not sure|unsure|uncertain)\b',value):return {'kind':'uncertain','levels':numbers}
    explicit=re.search(r'\bi (?:would )?(?:choose|selected|select|prefer|pick)\s+(?:readiness )?(?:level\s*)?([1-9])\b|\bmy (?:readiness )?level is\s+([1-9])\b|\bi think\s+(?:level\s*)?([1-9])(?:\s+(?:would be better|is better|fits me better))?(?:\s+because\b.*)?$',value)
    tentative=re.search(r'\bi would probably say\s+(?:level\s*)?([1-9])(?:\s+because\b.*)?$',value)
    literal=re.fullmatch(r'(?:level\s*)?([1-9])[.! ]*',value)
    if explicit or tentative or literal:
        match=explicit or tentative or literal
        level=next(int(n) for n in match.groups() if n)
        return {'kind':'selected','level':level,'confidence':'tentative' if tentative else 'stated'}
    return {'kind':'other'}


def _assessment_question(text):
    value=str(text).strip()
    greek=any('\u0370' <= char <= '\u03ff' for char in value)
    if '?' in value or ';' in value or (';' in value and greek):
        return True
    return bool(re.match(r"^(?:why|how|what|which|who|when|where|can|could|would|does|did|is|are)\b|"
                         r"^(?:please\s+)?(?:explain|tell me|help me understand)\b|"
                         r"^(?:i (?:do not|don't) understand|i am confused about|i'm confused about)\b",
                         value,re.I) or bool(re.match(r'^(?:γιατί|πώς|τι|ποιο|μπορείς|μπορώ|εξηγήστε|εξήγησε)\b',value,re.I)))


def participant_score_text(value):
    """Remove internal anchor identifiers from scorer prose before display/export."""
    text=str(value or '')
    internal_id=(r'(?:m\d+|x\d+|evidence[- ]\d+(?:[-–]\d+)?|indicator[- ]\d+|'
                 r'anchor[-_]\d+|(?:citizen_short|citizen_extended|organisational|technical|technology)-[1-9])')
    # Remove possessive grammar attached to an internal ID as well. Leaving
    # the suffix behind produced participant-facing fragments such as "'s
    # requirement" after the identifier was correctly hidden.
    text=re.sub(r'\b'+internal_id+r"['’]s\b",'',text,flags=re.I)
    id_list=internal_id+r'(?:\s*(?:,|and|&)\s*(?:'+internal_id+r'|\d+))*'
    text=re.sub(r',?\s*(?:which\s+)?(?:is\s+)?(?:met|supported|shown|demonstrated|evidenced)\s+by\s+'+id_list,
                '',text,flags=re.I)
    text=re.sub(r'\b'+id_list+r'\b','',text,flags=re.I)
    text=re.sub(r'\b'+internal_id+r'\b','',text,flags=re.I)
    text=re.sub(r'\s+([.,;:!?])',r'\1',text)
    text=re.sub(r',\s*\)',')',text)
    text=re.sub(r'\(\s*,','(',text)
    text=re.sub(r'\(\s*[.,;:!?\s]*\)','',text)
    text=re.sub(r'\(\s*(?:or|and)\s+above\s*\)','',text,flags=re.I)
    text=re.sub(r'(?<!\w)[,;:]\s*([,;:])',r'\1',text)
    text=re.sub(r'\s+([.,;:!?])',r'\1',text)
    return re.sub(r'\s{2,}',' ',text).strip()


def score_evidence_mode(objective):
    """Label question intent without copying interviewer wording into scoring input."""
    if objective in {'conditions','conditions_why','decisions_should','meaningful',
                     'participation_capability','influence_evidence','problem_action',
                     'escalation','ongoing_role','hypothetical_comparison'}:
        return 'hypothetical_or_normative'
    if objective in {'opportunity','participation','feedback_outcome','demonstration',
                     'demonstration_view','local_basis','healthcare_detail'}:
        return 'reported_experience_or_prior_knowledge'
    return 'open_or_other'


def explicit_profile(text):
    """Recognise a plainly selected perspective; never infer it from occupation."""
    value = text.strip().casefold()
    labels = {'a':'citizen','a. citizen':'citizen','b':'organisational','b. organisation or institution':'organisational','c':'technical','c. technology expert or researcher':'technical'}
    if value.rstrip('.!?') in labels: return labels[value.rstrip('.!?')]
    choices = {
        'citizen': r'\b(?:citizen|personal (?:view|views|perspective)|my own view|my own views|my own perspective|for myself|answer(?:ing)? as a citizen|as a resident|citizen perspective)\b',
        'organisational': r'\b(?:organisation or institution|organization or institution|our organisation responsibilities|our organization responsibilities|(?:on behalf of|representing|speaking for|answering for) (?:an? |my |our )?(?:organisation|organization|institution|municipality|team)|representing (?:an )?organisation|representing (?:an )?organization|organisation(?:al)? perspective|organization perspective|our team responsibilities|team responsibilities)\b',
        'technical': r'\b(?:technology subsystem|technical system|technical perspective|technology perspective|technology expert|technical object|technology component)\b',
    }
    matches = [profile for profile, pattern in choices.items() if re.search(pattern, value)]
    if len(matches) == 1:
        return matches[0]
    # A bare response to the explicit opening choice is an unambiguous selection.
    bare = {'citizen':'citizen', 'personal':'citizen', 'organisation':'organisational',
            'organization':'organisational', 'organisational':'organisational',
            'organizational':'organisational', 'technology':'technical',
            'technical':'technical', 'technology expert':'technical'}
    if value.rstrip('.!?') in bare:
        return bare[value.rstrip('.!?')]
    return None


def withheld_area(text):
    return bool(re.search(r'\b(?:prefer not|withhold|keep (?:it|this) general|do not know|don.t know|unknown|not sure|not known)\b', text, re.I))


_CITY_NLP = None
_CITY_NLP_UNAVAILABLE = False


def looks_like_city_or_urban_area(text):
    """Accept a participant-supplied location label without geocoding it.

    The value is only recorded as unverified context. spaCy's English NER is
    not a safe acceptance gate for multilingual names or unfamiliar places.
    This guard only rejects empty, oversized and sentence-like submissions;
    it makes no claim that a place exists or that a service operates there.
    """
    value=re.sub(r'\s+',' ',str(text or '')).strip()
    if not value or len(value)>100 or len(value.split())>8 or re.search(r'[.!?].+\S', value):
        return False
    return True


def explicit_capacity_choice(profile, quote):
    """Reject ambiguous role descriptions; this never infers capacity from a job."""
    patterns = {'citizen':r'personal|citizen|resident|myself|own views?|my views?',
                'organisational':r'organi[sz]ation|on behalf|representing|team|institution|unit.*responsibil',
                'technical':r'technical|technology|system|component|subsystem'}
    matches = [key for key,pattern in patterns.items() if re.search(pattern,quote,re.I)]
    if profile not in matches:return False
    return len(matches)==1 or bool(re.search(r'prefer|choos|today|personal views|own views|on behalf|answer.*as',quote,re.I))


def _assessment_failure_category(exc):
    """Classify unavailable processing separately from a scientific abstention."""
    from .exception_diagnostics import category
    code=getattr(exc,'code',None)
    if code=='source_permission':return 'source_permission'
    if code=='service_busy':return 'rate_limited'
    if code=='truncated':return 'invalid_output'
    return {'provider_transport':'transport_failure','provider_http_failure':'provider_failure',
            'timeout_or_cancellation':'timeout','budget_exhausted':'budget_exhausted',
            'schema_validation':'invalid_output','privacy_rejection':'privacy_failure',
            'evidence_validation':'invalid_evidence'}.get(category(exc),'assessment_failure')


class ChatSession:
    is_fn_chat_session = True

    def __init__(self, bank, depth='short', synthetic=False, assisted=False, corpus=None, session_id=None):
        # FN chat is a session in its own right; API ownership and source provenance
        # live here instead of on a legacy ConversationSession wrapper.
        self.privacy_contract = PRIVACY_VERSION
        self.session_id = session_id or str(uuid4())
        self.edit_epoch = 0
        self.source_scales, self.source_register = load_rubrics()
        self.bank = deepcopy(bank)
        self.model_provenance = deepcopy(config('model'))
        from .model_spec import thinking_enabled,context_tokens,reasoning_tokens
        self.inference_configuration={'enable_thinking':thinking_enabled(),'context_tokens':context_tokens(),
            'reasoning_token_allowance':reasoning_tokens(),'reasoning_retention':'discarded',
            'reasoning_parser':'deepseek_r1' if thinking_enabled() else None}
        from .adaptive_interview import enabled as adaptive_enabled
        self.inference_configuration['fn_adaptive_mode']=adaptive_enabled()
        self.inference_configuration['fn_adaptive_policy']='natural-conversation-prototype-0.1' if adaptive_enabled() else None
        self.depth = depth
        self.depth_selection = None
        self.depth_history = []
        self.architecture_v2 = False
        self.conversation_focus = None
        self.assessment_evidence_review = None
        self.synthetic = synthetic
        self.assisted = assisted
        self.corpus = deepcopy(corpus)
        self.corpus_sha256 = sha256(json.dumps(self.corpus, sort_keys=True, ensure_ascii=False).encode()).hexdigest() if self.corpus is not None else ''
        self.withdrawn = False
        self.profile = None
        self.context = {'city': None, 'city_status': 'not_established', 'organisation_or_unit': '', 'responsibilities': '',
                        'technical_object': '', 'object_version': '', 'intended_environment': '',
                        'scope_status': 'not_established', 'technical_role': '', 'expertise': '', 'language': 'en'}
        self.stage = 'conversation'
        self.objective = 'perspective'
        self.covered = {}
        self.fn = FNInterview()
        self.inference_configuration['fn_interview_strategy']=self.fn.strategy
        self.partial = False
        self.review_step = None
        self._paused_stage = None
        self._paused_prompt = None
        self.messages = []
        # Hash-only, session-local receipts let screened exports avoid
        # rescanning identical immutable dialogue text. New or edited text has
        # a different digest and still crosses the full privacy boundary.
        self._screening_receipts = set()
        self.annotations = []
        self.priorities = []
        self.priority_history = []
        self.exposures = []
        self.preferences = []
        self.pending_comparison = None
        self.pending_explanation = False
        self.pending_correction = None
        self.visits = {}
        self.revision = 0
        self.calls = 0
        self.metrics = []
        self.failures = []
        self.routing_events = []
        self.decision_traces = []
        self.concerns = []
        self.adaptive_wordings = 0
        self.adaptive_probes = 0
        self.information_needs_handled = []
        self._last_decision = {}
        self.failed_turn_id = None
        self.suggestion = None
        self.initial_results = []
        self.participant_review = None
        self.reviewer_feedback = None
        # Reviewer comments on individual prompts are kept outside the dialogue
        # and are never included in respondent evidence or scoring input.
        self.question_feedback = {}
        self.indicator_results = []
        self.concern_projection = {'status':'not_run','version':1,'results':[]}
        self.stop_reason = None
        self.interview_termination_reason = None
        self.participant_review_completed = False
        self.started = time.monotonic()
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.assessment_started_at = None
        self.assessment_completed_at = None
        self._assistant(INTRODUCTION,act='introduction')
        self._assistant(PERSPECTIVE,'perspective')

    @property
    def state(self):
        return self.stage

    @property
    def current_question(self):
        message = next((row for row in reversed(self.messages) if row.get('role') == 'assistant'), None)
        return {'id': message['id']} if message else None

    @property
    def pending(self):
        return {'id': self.failed_turn_id} if self.failed_turn_id else None

    def _localized(self, english, greek):
        return greek if self.context.get('language')=='el' else english

    @property
    def information_exposures(self):
        return self.exposures

    def _rubric(self):
        value = rubric(self.bank, self.profile, self.depth)
        key = ('citizen_extended' if self.depth == 'adaptive' else 'citizen_'+self.depth) if self.profile=='citizen' else self.profile
        if value['source'] != self.source_register['sources'][key] or value['rubric_version'] != self.source_register['version']:
            raise ValueError('Interview sources changed during this conversation; start a new scoped session.')
        return value

    @property
    def limits(self):
        # Interview completion is methodological and participant-led. Aggregate
        # expenditure and rolling provider controls live in UsageBudget; fixed
        # session turn/call/elapsed ceilings are not readiness or safety rules.
        return {'turns':None,'calls':None,'processing_seconds':None}

    def _call_limit_allows(self, reserve=4):
        """Whether the optional legacy cumulative call limit permits work.

        Financial-budget mode disables cumulative call limits. Admission is
        then enforced by the shared financial and rolling-rate controls.
        """
        return True

    def _unresolved_summary_correction(self):
        return any(m.get('role')=='respondent' and m.get('active',True)
            and m.get('evidence_status')=='candidate_unreviewed' for m in self.messages)

    def _discard_unresolved_summary_corrections(self):
        """Keep the audit trail while honoring an explicit choice to leave originals."""
        for message in self.messages:
            if (message.get('role')=='respondent' and message.get('active',True)
                    and message.get('evidence_status')=='candidate_unreviewed'):
                message['active']=False
                message['evidence_status']='interaction_only'
                message['act']='correction_not_applied'

    def _assistant(self, text, objective=None, act='question'):
        text=text.replace('Which EU city or urban area would you like your answers to refer to?', 'Which EU city would you like your answers to refer to?')
        require_safe_data({'text': text},screening_receipts=self._screening_receipts)
        from .privacy import screened_text_receipt
        self._screening_receipts.add(screened_text_receipt(text))
        # Explicit acts plus broad response-seeking wording cover questions
        # generated by both the registered flow and the natural interviewer.
        eligible=question_feedback_eligible({'role':'assistant','act':act,'text':text})
        row={'id': f'm{len(self.messages)+1}', 'role': 'assistant', 'text': text,
             'objective_id': objective, 'act': act, 'revision': self.revision,
             'question_feedback_eligible':eligible}
        if eligible:
            row['question_feedback_number']=1+sum(question_feedback_eligible(message) for message in self.messages)
        self.messages.append(row)
        if objective and act in {'question','authored_fallback'}:
            self.pending_question={'id':self.messages[-1]['id'],'display_id':self.messages[-1]['id'],
                'objective_id':objective,'text':text,'model_generated':False}
        if self.profile and act in {'scale_disclosure','methodology','self_assessment_scale'}:
            self.messages[-1]['scale']=deepcopy(self._rubric())
        return self.messages[-1]

    def _user(self, text, evidence=True, act='answer', evidence_status=None):
        if sum('\u0370' <= char <= '\u03ff' for char in text) >= 3:
            self.context['language']='el'
        require_safe_data({'text': text},screening_receipts=self._screening_receipts)
        from .privacy import screened_text_receipt
        self._screening_receipts.add(screened_text_receipt(text))
        row = {'id': f'm{len(self.messages)+1}', 'role': 'respondent', 'text': text,
               'objective_id': self.objective, 'act': act, 'active': True,
               'profile': self.profile, 'scope_revision': 1, 'revision': self.revision,
               'evidence_status': evidence_status or ('respondent_provided' if evidence else 'interaction_only'),
               'interpretation_status': 'interpretation_unreviewed',
               'provenance': 'facilitator_entered_respondent_words' if self.assisted else 'respondent_entered',
               'information_exposure_ids': [e['id'] for e in self.exposures]}
        previous=next((m for m in reversed(self.messages) if m['role']=='assistant'),None)
        if getattr(self,'architecture_v2',False):
            # Natural turns do not update the legacy objective scheduler's
            # pending_question. Link each response to the actual preceding
            # interviewer turn so short answers retain their conversational
            # meaning during review and scoring.
            relevant=next((m for m in reversed(self.messages) if m['role']=='assistant'
                           and m.get('act') not in {'introduction','failure'}),None)
            if relevant:row['in_reply_to']=relevant['id']
        else:
            pending=getattr(self,'pending_question',None)
            if pending and evidence and not pending.get('answered'):
                row['in_reply_to']=pending['display_id']
            elif previous:row['in_reply_to']=previous['id']
        self.messages.append(row)
        from .execution_trace import emit
        emit('input.screen', data={'message':row,'target':self.objective},component='chat_session._user')
        if act!='answer':emit('route',data={'path':'review' if self.stage in {'review','review_addition'} else 'admin','intent':act},component='chat_session._user')
        return row

    def active_evidence(self):
        return [m for m in self.messages if m['role'] == 'respondent' and m['active']
                and m['evidence_status'] == 'respondent_provided'
                and (not self.architecture_v2 or
                     (m.get('interpretation_status') == 'assessment_reviewed'
                      and m.get('act') in {'answer','correction'}))]

    def respondent_messages(self):
        """Original screened respondent turns; candidates are not evidence."""
        return [m for m in self.messages if m.get('role') == 'respondent' and m.get('active')
                and m.get('evidence_status') in {'candidate_unreviewed', 'respondent_provided'}
                and m.get('act') in {'answer', 'retry_request', 'correction'}]

    def _invalidate(self, reason):
        if self.suggestion or self.indicator_results:
            self.initial_results.append({'suggestion': deepcopy(self.suggestion),
                'indicator_results': deepcopy(self.indicator_results), 'reason': reason,
                'revision': (self.suggestion or {}).get('revision',self.revision), 'invalidated_at_revision':self.revision})
        self.suggestion = None
        self.indicator_results = []
        if self.participant_review: self.participant_review['status'] = 'pending_after_new_evidence'

    def _all_objectives(self):
        return objectives(self.profile, self.depth)

    def _fallback_question(self, answer=''):
        node = self.fn.current(self.profile, self.depth, self.objective)
        if node:
            return 'Could you clarify your answer to this question: '+node['canonical_question']
        return 'Which point would you like to clarify before we finish?'

    def _fallback_source(self, answer=''):
        stage = self.fn.stage_for(self.profile, self.depth, self.objective)
        return {**deepcopy(self._rubric()['source']), 'locator':(stage or {}).get('source_locator'),
                'specification_version':self.fn.version} if self.profile else None

    def _discussion_progress(self):
        if self.fn.strategy == 'model_led_fn' and self.fn.model_led_ready(self.profile):
            gaps=self.fn.model_led_gaps(self.profile,self.depth,self.concerns)
            remaining=self.fn.current(self.profile,self.depth,gaps[0]) if gaps else None
            unconsidered=self.fn.model_led_unconsidered_stages(self.profile,self.depth,self.concerns)
        else:
            remaining = self.fn.next(self.profile, self.depth, self.concerns)
        return {'may_propose_conclusion': self.profile is not None and (
                    not unconsidered if self.fn.strategy == 'model_led_fn' and self.fn.model_led_ready(self.profile)
                    else remaining is None),
                'remaining_evidence_goal': (remaining or {}).get('id'),
                'unconsidered_stage_ids':[s['id'] for s in unconsidered]
                    if self.fn.strategy == 'model_led_fn' and self.fn.model_led_ready(self.profile) else [],
                'meaning':'Exploration and acknowledged uncertainty control completion; turn count is only an operational safeguard.'}

    def _request(self, answer, comparison=False):
        if self.architecture_v2:
            conversation = [{'role': 'assistant' if row['role'] == 'assistant' else 'user',
                             'content': row['text']} for row in self.messages
                            if row.get('role') in {'assistant', 'respondent'}
                            and row.get('act') not in {'retry_request', 'failure', 'resume', 'pause'}]
            return {
                'profile': self.profile,
                'depth': self.depth,
                'language': self.context.get('language','en'),
                'scope': deepcopy(self.context),
                'focus': self.conversation_focus,
                'administrative_help': self.profile is None,
                'conversation': conversation,
            }
        # Preserve every original outside the prompt. Include bounded ORIGINALS;
        # omitted IDs are explicit and never claimed as considered at judgment.
        originals = self.active_evidence()
        latest = self.messages[-1] if self.messages else {}
        if latest.get('act')=='retry_request':
            latest=next((m for m in originals if m['id']==self.failed_turn_id),latest)
        current_id = latest.get('id') if latest.get('role')=='respondent' and latest.get('text')==answer else None
        active_ids = {m['id'] for m in originals}
        priority = next((p for p in reversed(self.priorities) if p['evidence_id'] in active_ids and p['evidence_id']!=current_id), None)
        priority_ids = {priority['evidence_id']} if priority else set()
        remaining_chars = max(0,4500-len(answer)-(len(priority['text']) if priority else 0))
        selected, size = [], 0
        for message in reversed(originals):
            if message['id']==current_id or message['id'] in priority_ids: continue
            if size + len(message['text']) > remaining_chars: continue
            selected.append({k: message[k] for k in ('id', 'text', 'objective_id')})
            size += len(message['text'])
        if priority:
            original=next(m for m in originals if m['id']==priority['evidence_id'])
            selected.append({k:original[k] for k in ('id','text','objective_id')})
        ids = {m['id'] for m in selected} | priority_ids
        if current_id: ids.add(current_id)
        previous_questions = [m['text'] for m in self.messages if m['role']=='assistant' and m.get('act') in {'question','authored_fallback'}]
        messages_by_id={m['id']:m for m in self.messages}
        exchanges=[]
        for row in originals:
            question=messages_by_id.get(row.get('in_reply_to'))
            if question and row['id']!=current_id:
                exchanges.append({'answer_id':row['id'],'answer':row['text'],'question':question['text']})
        current=next((row for row in self.messages if row['id']==current_id),None)
        last_question=messages_by_id.get((current or {}).get('in_reply_to'),{})
        pending=getattr(self,'pending_question',None)
        if pending and pending.get('objective_id')==self.objective:
            last_question=messages_by_id.get(pending['display_id'],last_question)
        if last_question.get('act')=='failure':
            last_question=next((m for m in reversed(self.messages) if m['role']=='assistant'
                and m.get('objective_id')==self.objective and m.get('act') in {'question','authored_fallback'}),{})
        from .chat_retrieval import retrieve_chat_context
        # Rank optional background using the actual screened answer. Concatenating
        # unrelated city/choice/evidence fields creates new prose that can be
        # misread as a person's name. Scope/memory remain structured below.
        from .fn_information import information_request_text
        query = information_request_text(answer) or answer
        if self.architecture_v2:
            retrieval = {'passages': [], 'guidance': [], 'status': 'model_optional_tool'}
        else:
            retrieval = retrieve_chat_context(self.corpus, self.profile, self.depth, query)
        self._last_decision['retrieval'] = retrieval
        model_led_active = self._model_led_active()
        fn_snapshot=self.fn.snapshot(self.profile,self.depth,self.objective,self.context,self.concerns,
                                     model_led_active=model_led_active)
        if model_led_active:
            self._last_decision['eligible_next_objectives']=deepcopy(fn_snapshot.get('eligible_next_objectives',[]))
        return {'answer': answer, 'profile': self.profile, 'context': self.context,
                'current_topic': self._current_topic(), 'depth': self.depth,
                'pending_question':deepcopy(getattr(self,'pending_question',None)),
                'selected_priorities':deepcopy(self.priorities),
                'discussion_progress': self._discussion_progress(),
                'fn': fn_snapshot,
                'retrieved_context': retrieval,
                'indicator_ids': [r['id'] for r in self.bank['indicators']],
                'original_context': list(reversed(selected)), 'priority_context': deepcopy(priority), 'current_answer_id': current_id, 'omitted_context_ids': [m['id'] for m in self.active_evidence() if m['id'] not in ids],
                'previous_questions': previous_questions, 'last_question':last_question.get('text'),
                'last_question_model_generated': last_question.get('model_generated', False),
                'answered_questions':exchanges[-4:],
                'validation_context':[{'id':row['id'],'text':row['text']} for row in originals],
                'comparison': comparison,
                'information_history': [{'text': e.get('text', e.get('explanation', '')), 'categories': e.get('categories', []), 'model_generated': e.get('kind') in {'general_model_information', 'retrieved_source_information'}} for e in self.exposures[-5:]],
                'recent_dialogue': [{**{k: m[k] for k in ('role','text')}, 'model_generated': m.get('model_generated', False)} for m in self.messages[-8:]]}

    def _model_led_active(self):
        if self.fn.strategy != 'model_led_fn' or not self.profile:
            return False
        if self.fn.model_led_ready(self.profile):
            return True
        # The last stable context question hands control to Qwen on its answer.
        opening={'citizen':'drone_recognition','organisational':'remit','technical':'expertise'}
        return self.objective == opening.get(self.profile)

    def _current_topic(self):
        active = self.active_evidence()
        if active and active[-1].get('topic'):return active[-1]['topic']
        mentioned=[c for c in self.concerns if c['evidence_ids']]
        return mentioned[-1]['topic'] if mentioned else 'opening'

    def _apply_context_facts(self, result, answer, evidence_id):
        """Accept optional scope annotations only when their quote is exact."""
        accepted = []
        for fact in result.get('context_facts', []):
            value, field = fact['quote'].strip(), fact['field']
            if not value or value not in answer:
                continue
            if field in {'technical_object','object_version','responsibilities','organisation_or_unit'} and self.context.get(field) and value != self.context[field]:
                self._last_decision.setdefault('rejected_scope_annotations', []).append(field)
                continue
            if field == 'city':
                self.context['city'] = value
                self.context['city_status'] = 'respondent_provided_unverified'
            else:
                self.context[field] = value
                self.context['scope_status'] = 'respondent_described'
            accepted.append({'field': field, 'evidence_id': evidence_id,
                             'status': 'respondent_provided_unverified'})
        if accepted:
            row = next((m for m in reversed(self.messages) if m['role']=='respondent' and m['id']==evidence_id), None)
            if row:
                row['context_fields'] = [item['field'] for item in accepted]
        return accepted

    def _trace(self, before_id, before_state, error=None):
        new_messages = self.messages[before_id:]
        respondents = [m for m in new_messages if m['role'] == 'respondent']
        assistants = [m for m in new_messages if m['role'] == 'assistant']
        decision = deepcopy(self._last_decision)
        accepted_action = decision.get('accepted_action') or (assistants[-1].get('act') if assistants else 'recorded_without_reply')
        postcondition = decision.get('postcondition') or {
            'respondent_messages_added':len(respondents),
            'assistant_messages_added':len(assistants),
            'state_transition_applied':before_state != {'stage':self.stage,'objective':self.objective,'profile':self.profile,'revision':self.revision}}
        postcondition['profile_unchanged'] = self.profile == before_state['profile'] or before_state['profile'] is None
        # Verify effects against authoritative in-memory state rather than
        # trusting the model's action label or its concise justification.
        postcondition_checks = {
            'respondent_evidence_ids_exist': all(
                evidence_id in {m['id'] for m in self.active_evidence()}
                for evidence_id in [m['id'] for m in respondents if m.get('evidence_status') == 'respondent_provided']),
            'accepted_question_ids_exist': all(
                item['message_id'] in {m['id'] for m in self.messages if m['role'] == 'assistant'}
                for item in [{'message_id':m['id']} for m in assistants if m.get('act') in {'question','authored_fallback','wrap_offer'}]),
            'profile_remains_controller_selected': self.profile == before_state['profile'] or before_state['profile'] is None,
            'recorded_exposure_ids_exist': (
                not postcondition.get('exposure_recorded') or
                postcondition.get('exposure_id') in {exposure['id'] for exposure in self.exposures}),
            'controller_state_matches_observation': postcondition.get('state_transition_applied', True) ==
                (before_state != {'stage':self.stage,'objective':self.objective,'profile':self.profile,'revision':self.revision})
                if 'state_transition_applied' in postcondition else True,
        }
        if decision.get('assessment') is not None:
            postcondition_checks['assessment_matches_controller_result'] = (
                decision['assessment'].get('selected_anchor_id') == (self.suggestion or {}).get('anchor_id') and
                decision['assessment'].get('status') == (self.suggestion or {}).get('status'))
        retrieval = decision.get('retrieval', {'status':'not_used','guidance':[],'passages':[]})
        retrieval_trace = {'status':retrieval.get('status'), 'guidance':[], 'passages':[],
            'model_referenced_source_ids':deepcopy(decision.get('source_ids',[])),
            'controller_rendered_source_id':postcondition.get('participant_text_from_source')}
        for group in ('guidance','passages'):
            for item in retrieval.get(group, []):
                retrieval_trace[group].append({key:deepcopy(item.get(key)) for key in
                    ('id','source','source_type','source_status','source_verification','permitted_use') if key in item})
        self.decision_traces.append({'turn_id': len(self.decision_traces) + 1,
            'profile': self.profile, 'strategy':self.fn.strategy, 'current_topic': self._current_topic(),
            'respondent_evidence_ids': [m['id'] for m in respondents if m.get('evidence_status') == 'respondent_provided'],
            'accepted_actions': [{'act': m.get('act'), 'message_id': m['id']} for m in assistants],
            'accepted_questions': [{'message_id':m['id'],'text':m['text'],'act':m.get('act')}
                for m in assistants if m.get('act') in {'question','authored_fallback','wrap_offer'}],
            'model_proposal': {key: decision[key] for key in ('proposed_action','act','topic','respondent_intent','question_goal','justification','considered_alternatives','evidence_ids','source_ids','uncertainty','next_goal_id','question_purpose') if key in decision},
            'eligible_next_objectives':deepcopy(decision.get('eligible_next_objectives',[])),
            'model_led_plan_rejected':decision.get('model_led_plan_rejected'),
            'question_wording_fallback':deepcopy(decision.get('question_wording_fallback')),
            'model_led_transition':deepcopy(decision.get('model_led_transition')),
            'action_validation': {'validated_action':decision.get('validated_action'),
                'decision':'rejected_or_fallback' if decision.get('fallback_used') or decision.get('rejected_action_reasons') else 'accepted',
                'rejection_reasons':deepcopy(decision.get('rejected_action_reasons',[]))},
            'retrieval': retrieval_trace,
            'fallback_source':decision.get('fallback_source'),
            'closing_policy':self._discussion_progress(),
            'fn_stage':decision.get('fn_stage'), 'fn_coverage':decision.get('fn_coverage',[]),
            'score_flag_diagnostics': deepcopy(decision.get('score_flag_diagnostics')),
            'depth_change':deepcopy(decision.get('depth_change')),
            'assessment': deepcopy(decision.get('assessment')),
            'validated_context_facts': decision.get('validated_context_facts', []),
            'concerns': deepcopy(self.concerns),
            'indicator_mappings': [{'evidence_id':row['evidence_id'],'indicator_ids':row['indicator_ids'],
                'status':'candidate_unreviewed' if row['evidence_id'] in {m['id'] for m in self.active_evidence()} else 'superseded'}
                for row in self.annotations],
            'validation': decision.get('validation', {'privacy':'passed','evidence_integrity':'original_text_authoritative'}),
            'rejected_optional_annotations': decision.get('rejected_optional_annotations', []),
            'controller_execution': {'accepted_action':accepted_action,
                'postcondition':postcondition, 'observed_postcondition_checks':postcondition_checks,
                'all_observed_postconditions_passed':all(postcondition_checks.values()),
                'state_before':before_state,'state_after':{'stage':self.stage,'objective':self.objective,'profile':self.profile,'revision':self.revision}},
            'execution': {'model_calls': decision.get('model_calls',0),
                'latency_seconds': decision.get('latency_seconds',0),
                'prompt_context_selection':decision.get('prompt_context_selection'),
                'fallback_used': decision.get('fallback_used',False), 'error':error or decision.get('error')}})

    def _generate(self, client, request):
        if not self._call_limit_allows():
            raise AssessmentError('Chat call limit.', code='budget', field='call_limit')
        started = time.monotonic()
        try:
            result = client.turn(request)
            # Validate injected fixture clients through the identical public contract.
            from .chat_client import validate_reply
            checked = validate_reply(result, request)
            # ChatClient may attach this server-internal recovery signal after
            # its first validation. Preserve it across the session's contract
            # validation; it contains no respondent text and is consumed only
            # by the controller below.
            if result.get('_priority_annotation_missing'):
                checked['_priority_annotation_missing'] = True
            if result.get('_model_led_plan_rejected'):
                checked['_model_led_plan_rejected'] = result['_model_led_plan_rejected']
            return checked
        finally:
            metrics = getattr(client, 'last_metrics', {})
            observed = metrics.get('generation_calls')
            calls = observed if observed is not None else 1
            elapsed = round(time.monotonic()-started, 3)
            self.calls += calls
            self._last_decision['prompt_context_selection'] = deepcopy(getattr(client,'last_context_selection',None))
            self._last_decision['model_calls'] = self._last_decision.get('model_calls',0) + calls
            self._last_decision['latency_seconds'] = round(self._last_decision.get('latency_seconds',0)+elapsed,3)
            self.metrics.append({'generation_calls': observed, 'wall_seconds': elapsed,
                                 'tokenize_calls':metrics.get('tokenize_calls'),
                                 'prompt_tokens':metrics.get('prompt_tokens'),
                                 'generated_tokens':metrics.get('generated_tokens'),
                                 'reasoning_characters':metrics.get('reasoning_characters',0),
                                 'reasoning_enabled':getattr(client,'last_settings',{}).get('enable_thinking',False),
                                 'generation_http_seconds':metrics.get('generation_http_seconds'),
                                 'model_wait_seconds':metrics.get('model_wait_seconds'),
                                 'diagnostics': [{key:deepcopy(entry[key]) for key in (
                                     'stage','phase','failure','http_status','prompt_tokens','max_output_tokens',
                                     'completion_status','validation_field','validation_fields','thinking_detected',
                                     'reasoning_enabled','reasoning_characters','field_paths','privacy_boundary','transport_attempt') if key in entry}
                                     for entry in getattr(client,'last_diagnostics',[])[-6:]],
                                 'context_ids': getattr(client,'last_context_selection',{}).get('context_ids',[m['id'] for m in request['original_context']]),
                                 'prompt_context_selection':deepcopy(getattr(client,'last_context_selection',None)), 'current_answer_id':request['current_answer_id'],
                                 'priority_evidence_id':(request['priority_context'] or {}).get('evidence_id'),
                                 'omitted_context_ids': getattr(client,'last_context_selection',{}).get('omitted_context_ids',request['omitted_context_ids'])})

    def _ask_fn(self, node, act='question'):
        self.objective = node['id']
        if node['id'] not in self.fn.asked: self.fn.asked.append(node['id'])
        preface = str(node.get('preface', '')).strip()
        if node['id']=='organisation_context':
            text=node['canonical_question'].strip()
            if preface:text+=' '+preface
        else:
            text = node.get('preface', '')
            if text: text += '\n\n'
            text += node['canonical_question']
        scoped_technical_preface = False
        if (self.profile == 'technical'
                and node['id'] in {'controlled', 'representative', 'complete'}
                and self.context.get('technical_object')):
            scoped_technical_preface = True
            obj = self.context['technical_object'][:180]
            text = ('Please answer for the assessed object (' + obj +
                    '). Distinguish tests of this component from tests of an integrated drone system.\n\n' + text)
        if node['id']=='citizen_duration':text=CITIZEN_DURATION
        raised=self._raised_topics()
        if self.profile=='citizen' and node['id']=='open_more' and len(raised)==1:
            topic=raised[0]['topic']
            text=f"You've mentioned {topic} so far. Is there anything else about healthcare drone services that matters to you, or is {topic} the main issue you'd like us to focus on?"
        if node['id']=='priorities':text+='\nYou can choose just one issue if that is what matters to you.'
        educational=self.profile=='citizen' and node['id']=='drone_explanation'
        if educational:
            text+='\n\n'+EDUCATIONAL_OPTIONS+'\n\nYou can also decline the explanation and continue.'
        if node['response_type'] == 'suggested_topics' or (node['id']=='priorities' and self.profile=='technical') or node['response_type']=='display':
            topics=specification()['topic_suggestions'][flow_key(self.profile,self.depth)]
            text += '\n' + '\n'.join('• '+topic for topic in topics)
            self.exposures.append({'id':f'x{len(self.exposures)+1}','kind':'suggested_topics',
                'topics':deepcopy(topics),'revision':self.revision,'prior_knowledge':False,'actual_activity':False})
            for topic in topics:
                existing=next((c for c in self.concerns if c['topic'].casefold()==topic.casefold()),None)
                if existing:existing['suggested_by_interviewer']=True
                else:self.concerns.append({'topic':topic,'kind':'suggested_topic','evidence_ids':[],
                    'spontaneously_raised':False,'suggested_by_interviewer':True,'selected_priority':False,
                    'explored':False,'priority':False,'indicator_ids':[],'mapping_status':'not_mapped','interpretation_status':'not_respondent_evidence'})
        self._assistant(text, self.objective, act)
        self.messages[-1]['source'] = {**deepcopy(self._rubric()['source']),
            'locator':node['source_locator'], 'specification_version':self.fn.version,
            'wording':'authored adaptation' if 'authored' in node['source_locator'] or node['id']=='organisation_context' else 'canonical question'}
        if scoped_technical_preface:
            self.messages[-1]['source']['wording']='authored scoped preface with unchanged canonical question'
        if educational:
            self.messages[-1]['resource']=deepcopy(EASA_BASICS)
            self.messages[-1]['source']['adaptation']='optional educational exit'
            if not any(e.get('kind')=='external_resource_offered' for e in self.exposures):
                self.exposures.append({'id':f'x{len(self.exposures)+1}','kind':'external_resource_offered',
                    'resource':deepcopy(EASA_BASICS),'engagement':'offered_not_verified',
                    'prior_knowledge':False,'actual_activity':False,'revision':self.revision})
        if node['id']=='citizen_duration' or (node['id']=='open_more' and len(raised)==1) or node['id']=='priorities':
            self.messages[-1]['source']['wording']='authored adaptation of FN question'

    def _ask_model_led(self, node, text, purpose=''):
        """Accept a validated model question for one registered FN goal."""
        self.objective=node['id']
        if node['id'] not in self.fn.asked:self.fn.asked.append(node['id'])
        # A model-selected objective does not waive its registered scenario or
        # scope preface. These are essential context, not canonical-question
        # wording, and must be shown together in the participant message.
        prefixes=[]
        if self.profile=='technical' and node['id'] in {'controlled','representative','complete'} and self.context.get('technical_object'):
            obj=self.context['technical_object'][:180]
            prefixes.append('Please answer for the assessed object ('+obj+'). Distinguish tests of this component from tests of an integrated drone system.')
        preface=str(node.get('preface','')).strip()
        normalized=' '.join(text.casefold().split())
        if preface and node['id']=='organisation_context':
            if ' '.join(preface.casefold().split()) not in normalized:
                text=text.rstrip()+' '+preface
        elif preface:
            prefixes.append(preface)
        prefix='\n\n'.join(dict.fromkeys(prefixes))
        if prefix and ' '.join(prefix.casefold().split()) not in normalized:
            text=prefix+'\n\n'+text
        self._assistant(text,node['id'],'question')
        self.messages[-1]['source']={**deepcopy(self._rubric()['source']),
            'locator':node['source_locator'],'specification_version':self.fn.version,
            'wording': ('Model wording checked by the controller with authored clarification' if node['id']=='organisation_context' and self.architecture_v2 else
                       'Model wording checked by the controller' if self.architecture_v2 else
                       'Qwen proposed; FN harness validated')}
        stage=self.fn.stage_for(self.profile,self.depth,node['id'])
        self.routing_events.append({'event':'model_led_question_accepted','objective_id':node['id'],
            'stage_id':stage['id'],'purpose':purpose[:180]})

    def _model_led_route(self, result, indicator_client=None, score_client=None):
        """Authorize Qwen's objective/question against evidence and FN state."""
        gaps=self.fn.model_led_gaps(self.profile,self.depth,self.concerns)
        unconsidered=self.fn.model_led_unconsidered_stages(self.profile,self.depth,self.concerns)
        interpretation=(result or {}).get('interpretation') or {}
        action=interpretation.get('action')
        if action=='explain':
            # An explanation is orthogonal to progression. The current answer
            # has already been retained; continue to the model's validated FN
            # target rather than asking permission or restarting the question.
            action=('advance' if self.fn.coverage.get(self.objective,{}).get('status')
                    in {'explored','unknown','declined','provided'} else 'clarify')
            interpretation['action']=action
        target=interpretation.get('next_goal_id')
        question=(result or {}).get('message','')
        plan_rejection=(result or {}).get('_model_led_plan_rejected')
        reason=None
        candidates=self.fn.model_led_next_objectives(self.profile,self.depth,self.concerns,self.objective)
        candidate_by_id={node['id']:node for node in candidates}
        if plan_rejection:
            codes=set(plan_rejection.split(','))
            if 'invalid_question_wording' in codes and target in candidate_by_id:
                question=candidate_by_id[target]['canonical_question']
                self.routing_events.append({'event':'model_question_wording_fallback',
                    'objective_id':target,'reason':'invalid_question_wording',
                    'fallback_source':'registered_fn_question','interpretation_reused':True})
                self._last_decision['question_wording_fallback']={'objective_id':target,
                    'fallback_source':'registered_fn_question','interpretation_reused':True}
                plan_rejection=','.join(code for code in plan_rejection.split(',') if code!='invalid_question_wording') or None
            if plan_rejection:
                reason='rejected_model_plan:'+plan_rejection
        # If a validly interpreted answer is followed by an invalid target, the
        # evidence remains committed. Select a bounded bridge from the currently
        # eligible candidates rather than rerunning interpretation or asking a
        # closed question again.
        if reason:
            eligible=[node for node in candidates if node['id']!=self.objective]
            if eligible:
                stage_ids=[stage['id'] for stage in unconsidered]
                first_stage=next((sid for sid in stage_ids if any(
                    self.fn.stage_for(self.profile,self.depth,n['id'])['id']==sid for n in eligible)),None)
                pool=[n for n in eligible if self.fn.stage_for(self.profile,self.depth,n['id'])['id']==first_stage] if first_stage else eligible
                pool.sort(key=lambda n:(not self.fn._priority_relevant(n,self.concerns),
                    self.fn.nodes(self.profile,self.depth).index(n)))
                replacement=pool[0]
                self.routing_events.append({'event':'model_next_goal_fallback',
                    'rejected_goal':target,'fallback_goal':replacement['id'],
                    'reason':reason,'fallback_source':'eligible_fn_objective'})
                self._last_decision['next_goal_fallback']={'rejected_goal':target,
                    'fallback_goal':replacement['id'],'reason':reason,
                    'fallback_source':'eligible_fn_objective'}
                action='advance';target=replacement['id'];question=replacement['canonical_question'];reason=None
        topic_bridge=self._required_topic_sequence_goal(action, target, reason)
        if topic_bridge:
            target=topic_bridge['id']
            action='advance'
            question=topic_bridge['canonical_question']
            reason=None
            self._last_decision['topic_sequence_bridge']={'goal':target,
                'source_locator':topic_bridge['source_locator'],'reason':'open discussion precedes suggested issues; no respondent concern recorded'}
        if action=='conclude':
            if not unconsidered:
                self.fn.next_action='model_led_conclude_accepted'
                self.stop_reason='fn_goals_explored_with_uncertainty' if self.fn.unresolved_gaps else 'fn_goals_explored'
                # Uncertainty documented during an otherwise completed interview
                # is not an early/partial termination or a readiness penalty.
                self._last_decision['model_led_transition']={'accepted':True,'action':'conclude','remaining_goals':[]}
                self._report(indicator_client,score_client)
                return
            reason='required_fn_stages_remain'
            first_stage=unconsidered[0]
            target=next((q['id'] for q in first_stage['questions']
                         if self.fn.applicable(q,self.concerns)
                         and q['id'] in candidate_by_id),None)
            if target is None:
                target=next((q['id'] for q in first_stage['questions']
                             if self.fn.applicable(q,self.concerns)),None)
            action='advance'
            question=self.fn.current(self.profile,self.depth,target)['canonical_question'] if target else ''
        node=self.fn.current(self.profile,self.depth,target) if isinstance(target,str) else None
        if action not in {'advance','follow_up','clarify'}:
            reason=reason or 'unsupported_or_missing_action'
        elif node is None:
            reason=reason or 'unknown_goal'
        elif action=='advance' and target not in candidate_by_id:
            reason=reason or 'goal_not_eligible'
        elif (node is not None and node['id']==self._topic_menu_goal()
              and any(row.get('selected_priority') or
                      (row.get('topic_type')=='concern' and row.get('evidence_ids')
                       and row.get('kind')!='suggested_topic') for row in self.concerns)):
            reason=reason or 'topic_menu_unnecessary_after_concern_or_priority'
        elif action in {'follow_up','clarify'} and (
                target!=self.objective or self.fn.followups.get(target,0)>=1 or
                (self.fn.coverage.get(target,{}).get('status') in
                 {'explored','unknown','declined','not_applicable','provided','unresolved'}
                 and interpretation.get('answer_kind')!='partial')):
            reason=reason or 'follow_up_not_materially_unresolved'
        elif not self.fn.applicable(node,self.concerns):
            reason=reason or 'goal_not_applicable'
        elif (self.profile=='citizen' and self.fn.coverage.get('drone_explanation',{}).get('status')=='provided'
              and node['id'] in {'drone_recognition','drone_description'}
              and action in {'follow_up','clarify'}):
            reason=reason or 'prior_knowledge_probe_closed_after_explanation'
        elif self.fn.coverage.get(node['id'],{}).get('status') in {'explored','unknown','declined','not_applicable','provided','unresolved'}:
            if action not in {'follow_up','clarify'} or self.fn.followups.get(node['id'],0)>=1:
                reason=reason or 'goal_already_addressed'
        elif action in {'follow_up','clarify'} and node['id']!=self.objective:
            reason=reason or 'clarification_must_target_current_goal'
        if not reason and action in {'advance','follow_up','clarify'}:
            from .chat_client import _quality_issues
            active=self.active_evidence()
            current=active[-1]['text'] if active else ''
            request={'answer':current,'context':self.context,'previous_questions':[
                m['text'] for m in self.messages if m['role']=='assistant' and m.get('act') in {'question','authored_fallback'}],
                'validation_context':[{'id':m['id'],'text':m['text']} for m in active]}
            issues=_quality_issues(question,request,None,'ask_question')
            # Preserve the FN scenario when a model compresses a question into
            # a context-free fragment, and never ask an uninformed participant
            # to define a drone after the approved explanation was supplied.
            exposure_given=(self.profile=='citizen' and any(
                row.get('kind') in {'FN_explanation','authored_general_background'}
                and ('drone_definition' in row.get('categories',[]) or
                     any('drone' in str(value).casefold() for value in row.get('categories',[])))
                for row in self.exposures))
            asks_for_drone_definition=bool(re.search(
                r'\b(?:explain|describe|define|what)\b.{0,50}\bdrone\b|\bwhat\s+is\s+a\s+drone\b',
                question,re.I))
            if exposure_given and asks_for_drone_definition:
                issues.append('repeats_supplied_drone_definition')
            if target in {'problem_action','problem_response'} and re.fullmatch(
                    r'\s*(?:and\s+)?what would you do\??\s*',question,re.I):
                issues.append('problem_scenario_missing')
            if 'problem_scenario_missing' in issues and node.get('canonical_question'):
                question=node['canonical_question']
                issues=[issue for issue in issues if issue!='problem_scenario_missing']
                self.routing_events.append({'event':'model_question_wording_fallback',
                    'objective_id':target,'reason':'problem_scenario_missing',
                    'fallback_source':'registered_contextual_fn_question',
                    'interpretation_reused':True})
                self._last_decision['question_wording_fallback']={'objective_id':target,
                    'reason':'problem_scenario_missing','fallback_source':'registered_contextual_fn_question',
                    'interpretation_reused':True}
            if issues:reason='question_quality:'+','.join(issues)
        if not reason and node:
            if action in {'follow_up','clarify'}:
                self.fn.followups[node['id']]=self.fn.followups.get(node['id'],0)+1
            self.fn.next_action='model_led_question'
            stage=self.fn.stage_for(self.profile,self.depth,target)
            self._last_decision['model_led_transition']={'accepted':True,'action':action,
                'proposed_goal':target,'stage_id':stage['id'],
                'purpose':interpretation.get('question_purpose','')[:180],'remaining_goals':gaps}
            if node['id']==self._topic_menu_goal():
                # These profile-specific, source-defined topic prompts include
                # FN's own examples. Model-led progression may choose this
                # objective, but the approved prompt/list remains controller-owned.
                self._ask_fn(node)
                if node.get('response_type') in {'display','suggested_topics'}:
                    self.fn.record(node['id'],None,'provided','provided')
                self.routing_events.append({'event':'fn_topic_menu_presented','objective_id':node['id'],
                    'profile':self.profile,'depth':self.depth,'respondent_concern_previously_raised':False})
                return
            self._ask_model_led(node,question,interpretation.get('question_purpose',''))
            return
        # A rejection after valid answer interpretation never invalidates its
        # coverage. Fall back only to an eligible, unanswered registered goal.
        fallback=next((node for stage in unconsidered for node in candidates
                       if self.fn.stage_for(self.profile,self.depth,node['id'])['id']==stage['id']),None)
        if fallback is None and candidates:
            fallback=sorted(candidates,key=lambda n:(not self.fn._priority_relevant(n,self.concerns),
                self.fn.nodes(self.profile,self.depth).index(n)))[0]
        self._last_decision['fallback_used']=True
        self._last_decision['model_led_transition']={'accepted':False,'action':action,
            'proposed_goal':target,'rejection_reason':reason,'remaining_goals':gaps,
            'fallback_goal':fallback['id'] if fallback else None}
        self.routing_events.append({'event':'model_led_proposal_rejected','reason':reason,
            'proposed_goal':target,'fallback_goal':fallback['id'] if fallback else None})
        if fallback:
            self.fn.next_action='bounded_methodology_bridge'
            self._ask_model_led(fallback,fallback['canonical_question'],'bounded eligible-goal fallback')
            return
        self.fn.next_action='model_led_conclude_after_coverage'
        self.stop_reason='fn_goals_explored_with_uncertainty' if self.fn.unresolved_gaps else 'fn_goals_explored'
        self._report(indicator_client,score_client)

    def _topic_menu_goal(self):
        """Return the registered profile's FN additional-topic prompt."""
        if not self.profile:return None
        key=flow_key(self.profile,self.depth)
        for stage in specification()['flows'].get(key,[]):
            for node in stage['questions']:
                if node['id']=='suggested_topics':return node['id']
                if self.profile=='technical' and node['id']=='priorities':return node['id']
        return None

    def _required_topic_sequence_goal(self, action, target, reason):
        """Preserve open-topic-before-suggestions and surface the FN menu when
        a respondent has not raised a concern. Uses profile-specific registered
        goals; it never assigns participant topics or readiness evidence.
        """
        if action not in {'advance','conclude'} or reason or not self.profile:
            return None
        key=flow_key(self.profile,self.depth)
        stages=specification()['flows'].get(key,[])
        topic_stage=next((stage for stage in stages if any(q['id'] in {
            'open_priorities','open_more','different_impacts','requirements_open'}
            for q in stage['questions'])),None)
        if not topic_stage:return None
        considered={'explored','unknown','declined','not_applicable','provided','unresolved'}
        topic_index=stages.index(topic_stage)
        if any(self.fn.applicable(q,self.concerns)
               and self.fn.coverage.get(q['id'],{}).get('status') not in considered
               for stage in stages[:topic_index] for q in stage['questions']):
            # Do not let the no-concern branch jump over recognition or
            # awareness merely because later objectives are selectable.
            return None
        open_nodes=[q for q in topic_stage['questions'] if q['id'] in {
            'open_priorities','open_more','different_impacts','requirements_open'}]
        pending=next((q for q in open_nodes if self.fn.applicable(q,self.concerns)
                      and self.fn.coverage.get(q['id'],{}).get('status') not in considered),None)
        if pending and pending['id'] not in self.fn.asked and target!=pending['id']:
            return pending
        if pending:return None
        has_concern=any(row.get('topic_type','concern')=='concern' and row.get('evidence_ids')
            and row.get('kind')!='suggested_topic' for row in self.concerns)
        distinct_concerns={row['topic'].casefold() for row in self.concerns
            if row.get('topic_type')=='concern' and row.get('evidence_ids') and row.get('kind')!='suggested_topic'}
        priority_goal=self.fn.current(self.profile,self.depth,'priorities')
        if (len(distinct_concerns)>1 and priority_goal and 'priorities' not in self.fn.asked
                and self.fn.applicable(priority_goal,self.concerns)
                and self.fn.coverage.get('priorities',{}).get('status') not in considered and target!='priorities'):
            return priority_goal
        menu_id=self._topic_menu_goal()
        menu=self.fn.current(self.profile,self.depth,menu_id) if menu_id else None
        has_selected_priority=any(row.get('selected_priority') for row in self.concerns)
        if (not has_concern and not has_selected_priority and menu and menu not in self.fn.asked
                and self.fn.applicable(menu,self.concerns)
                and self.fn.coverage.get(menu_id,{}).get('status') not in considered
                and target!=menu_id):
            return menu
        return None

    def _adapt_next_fn_question(self, client, earlier_answer):
        """Present a source-mapped, context-aware next question when available.

        Failure is only a presentation fallback; the canonical FN question stays.
        Neither scope nor evidence coverage nor the next objective can change.
        """
        from .adaptive_interview import enabled, max_wordings, adaptive_goal
        if not enabled() or self.stage != 'conversation' or not earlier_answer:
            return
        node = self.fn.current(self.profile, self.depth, self.objective)
        if not node or not adaptive_goal(node):
            return
        if self.adaptive_wordings >= max_wordings(self.depth):
            return
        if not self.messages or self.messages[-1].get('role') != 'assistant' or self.messages[-1].get('act') != 'question':
            return
        original = self.messages[-1]['text']
        msg_id = self.messages[-1]['id']
        self.adaptive_wordings += 1
        try:
            request = self._request('', comparison=False)
            request['fn'] = self.fn.snapshot(self.profile,self.depth,self.objective,self.context,self.concerns)
            request['retrieved_context'] = {'guidance':[], 'passages':[], 'status':'not_required_for_wording'}
            request['answer'] = ''
            request['current_answer_id'] = None
            request['last_question'] = original
            request['recent_reply'] = earlier_answer[:1600]
            request['adaptive_wording'] = True
            request['previous_questions'] = request['previous_questions'][:-1]
            response=self._generate(client,request)
            candidate=response.get('message','').strip()
            # All generic wording/privacy/repetition validation is in ChatClient.
            if not candidate or response.get('_quality_issues') or candidate.count('?') != 1:
                raise ValueError('The generated question was not eligible.')
            # The same controller-owned question message and evidence goal remain.
            current=next((m for m in self.messages if m['id']==msg_id),None)
            if current is None or current['text'] != original or self.objective != node['id']:
                raise ValueError('The interview state changed during generation.')
            current['text']=candidate
            current['source']['canonical_question']=original
            current['source']['wording']='LLM_contextual_adaptation_pending_review'
            self.routing_events.append({'event':'adaptive_question','objective_id':node['id'],
                                        'message_id':msg_id,'canonical_retained':True})
        except (AssessmentError, ValueError, httpx.HTTPError) as exc:
            self.routing_events.append({'event':'adaptive_question_fallback','objective_id':node['id'],
                                        'reason':getattr(exc,'code','unavailable_or_ineligible')})

    def _respond_to_information_need(self, text, result=None, row=None, goal=None, retrieved_context=None):
        """Record one grounded explanation separately from respondent evidence.

        Classification and wording selection are pure helpers in
        :mod:`fn_information`; this method alone mutates session exposures and
        messages so information cannot enter the readiness evidence ledger.
        """
        from .fn_information import classify_information_request, select_information_responses

        result = result if isinstance(result, dict) else {}
        interpretation = result.get('interpretation') or {}
        retrieved_context = retrieved_context if isinstance(retrieved_context, dict) else {}
        retrieved = None
        if result.get('proposed_action') == 'provide_information':
            allowed = {passage['id']: passage for passage in retrieved_context.get('passages', [])}
            retrieved = next((allowed[sid] for sid in result.get('source_ids', []) if sid in allowed), None)

        current_goal = goal or self.objective
        request = classify_information_request(
            text, interpretation, current_goal, retrieved=bool(retrieved), exposures=self.exposures)
        categories = request['categories']
        if not categories:
            return False
        if request['duplicate']:
            self.routing_events.append({'event':'duplicate_information_request_not_repeated',
                'request_objective':current_goal,'categories':categories,
                'evidence_id':row.get('id') if row else None})
            return False

        linked_question = next((message for message in self.messages
            if row and message.get('id') == row.get('in_reply_to')), None)
        current_question = ((linked_question or {}).get('text')
            or (self.fn.current(self.profile, self.depth, current_goal) or {}).get('canonical_question', ''))
        plans = select_information_responses(
            categories, retrieved, self.exposures, current_goal, current_question,
            self.context.get('city') or '', request_text=request['request_quote'])
        if not plans:
            return False

        self.information_needs_handled.extend(categories)
        source_record = deepcopy(self._rubric()['source']) if self.profile else {}
        exposure_ids = []
        for plan in plans:
            category, answer = plan['category'], plan['text']
            source_passage_used = plan['source_passage_used']
            if source_passage_used:
                source_meta = deepcopy(retrieved.get('source', {}))
                source_meta['locator'] = source_meta.get('locator', 'registered retrieved passage')
                source_meta['status'] = source_meta.get('status', 'registered_retrieval')
                exposure_kind = 'retrieved_source_information'
            elif category == 'drone_definition':
                source_meta = {**source_record,
                    'locator':'SRAA Citizen interview example, drone explanation (registered FN wording)',
                    'status':'registered_source_wording'}
                exposure_kind = 'FN_explanation'
            else:
                source_meta = {**source_record,
                    'locator':'Authored general explanation; not a claim about local deployment',
                    'status':'author_adaptation_not_verbatim_FN'}
                exposure_kind = 'authored_general_background'

            exposure_id = f'x{len(self.exposures)+1}'
            exposure_ids.append(exposure_id)
            self.exposures.append({'id':exposure_id,'kind':exposure_kind,'categories':[category],
                'text':answer,'source':source_meta,'source_id':retrieved.get('id') if source_passage_used else None,
                'request_quote':request['request_quote'][:500],
                'request_evidence_id':row.get('id') if row else None,
                'request_objective':current_goal,
                'clarifies_question_id':(linked_question or {}).get('id') if category=='clarify_current_question' else None,
                'clarifies_question':(linked_question or {}).get('text') if category=='clarify_current_question' else None,
                'prior_knowledge':False,'newly_supplied_information':True,
                'actual_activity':False,'revision':self.revision})
            if row is not None:
                row.setdefault('information_exposure_ids', []).append(exposure_id)

        self._assistant(' '.join(plan['text'] for plan in plans), act='supplied_information')
        self.routing_events.append({'event':'responded_to_information_need',
            'categories':categories,'request_evidence_id':row.get('id') if row else None,
            'evidence_scope':'information_exposure_only','prior_knowledge':False})
        repeated = [plan['category'] for plan in plans if plan['repeated_category']]
        if repeated:
            self.routing_events.append({'event':'repeat_explanation_shortened',
                'categories':repeated,'prior_explanation_reused':True})
        return True

    def _raised_topics(self):
        return [row for row in self.concerns if row.get('evidence_ids') and (
            row.get('spontaneously_raised') or row.get('selected_priority') or row.get('suggested_by_interviewer'))]

    def _select_depth(self, depth, provenance, evidence_id):
        previous=self.depth
        old_ids={q['id'] for q in self.fn.nodes('citizen',previous)}
        old_stage=self.fn.stage_for('citizen',previous,self.objective)
        self.depth=depth
        skipped=[]
        if previous!=depth and old_stage:
            for stage in self.fn.stages('citizen',depth):
                if stage['id']==old_stage['id']:break
                for q in stage['questions']:
                    if q['id'] not in old_ids and q['id'] not in self.fn.coverage:
                        self.fn.record(q['id'],None,'not_applicable');skipped.append(q['id'])
        selection={'depth':depth,'previous_depth':previous,'provenance':provenance,
                   'evidence_id':evidence_id,'source':deepcopy(self._rubric()['source']),
                   'revision':self.revision,'readiness_inferred':False,
                   'earlier_added_probes_not_reasked':skipped}
        self.depth_selection=selection
        self.depth_history.append(deepcopy(selection))
        self._last_decision['depth_change']=deepcopy(selection)

    def _duration_turn(self, text, skipped=False):
        row=self._user(text,False,'duration_selection')
        choice=('short','default_after_skip') if skipped else citizen_depth_choice(text,letters=True)
        if choice is None:
            if re.search(r'\b(?:what does|what is|explain|mean|how long|difference|what happens)\b',text,re.I):
                explanation=('The short style focuses on the most relevant issues. The extended style explores selected issues in more depth; it is not a promise of a fixed duration. You can still answer freely and ask questions in either style.')
                self._assistant(explanation,act='supplied_information')
                self.exposures.append({'id':f'x{len(self.exposures)+1}','kind':'authored_interaction_explanation',
                    'categories':['interview_depth'],'text':explanation,'source':{'status':'authored_application_explanation'},
                    'request_evidence_id':row['id'],'request_objective':'citizen_duration','prior_knowledge':False,
                    'newly_supplied_information':True,'actual_activity':False,'revision':self.revision})
            self._assistant('Would you prefer the short or extended conversation? If you are unsure, we can use the short style.', 'citizen_duration')
            return
        self._select_depth(*choice,row['id'])
        self.fn.record('citizen_duration',row['id'],'explored')
        self._assistant('We will use the '+('shorter' if self.depth=='short' else 'more detailed')+' conversation. You can change the depth or stop later.',act='depth_acknowledgement')
        self._route_fn()

    def _educational_exit(self, text):
        self._user(text,False,'educational_exit')
        self.partial=True;self.stage='ended';self.stop_reason='ended_early_after_recognition'
        self.failed_turn_id=None;self.fn.next_action='educational_exit'
        self.suggestion=None;self.indicator_results=[]
        self.exposures.append({'id':f'x{len(self.exposures)+1}','kind':'external_resource_selected',
            'resource':deepcopy(EASA_BASICS),'engagement':'selected_not_verified',
            'prior_knowledge':False,'actual_activity':False,'revision':self.revision})
        self._assistant('Thank you for taking part. You can read the educational resource below and finish for now. '
            'This is a partial, unassessed interview; no readiness level has been assigned.',act='educational_exit')
        self.messages[-1]['resource']=deepcopy(EASA_BASICS)

    def _route_fn(self, indicator_client=None, score_client=None):
        self.failed_turn_id=None
        if self.fn.strategy=='model_led_fn' and self.fn.model_led_ready(self.profile):
            gaps=self.fn.model_led_gaps(self.profile,self.depth,self.concerns)
            unconsidered=self.fn.model_led_unconsidered_stages(self.profile,self.depth,self.concerns)
            if not unconsidered:
                self.fn.next_action='conclude_after_covered_stages'
                self.stop_reason='fn_goals_explored_with_uncertainty' if self.fn.unresolved_gaps else 'fn_goals_explored'
                self._report(indicator_client,score_client)
                return
            first=unconsidered[0]
            goal=next((q['id'] for q in first['questions'] if self.fn.applicable(q,self.concerns)
                       and self.fn.coverage.get(q['id'],{}).get('status') not in
                       {'explored','unknown','declined','not_applicable','provided','unresolved'}),None)
            node=self.fn.current(self.profile,self.depth,goal) if goal else None
            if node is None:
                self.partial=True;self.stage='ended';self.stop_reason='model_led_stage_gap_without_safe_bridge'
                self.fn.next_action='operational_failure_partial'
                self._assistant('I cannot safely choose the next question right now. This is a partial conversation; your answers remain available for export.',act='partial_recovery')
                return
            self.fn.next_action='bounded_methodology_bridge'
            self.routing_events.append({'event':'model_led_controller_bridge','objective_id':node['id']})
            self._ask_fn(node,act='authored_fallback')
            return
        while True:
            node = self.fn.next(self.profile,self.depth,self.concerns)
            if not node:
                self.fn.next_action='conclude'
                self.stop_reason='fn_goals_explored_with_uncertainty' if self.fn.unresolved_gaps else 'fn_goals_explored'
                self.partial = any(r['status']=='unresolved' for r in self.fn.coverage.values())
                self._report(indicator_client,score_client)
                return
            self.fn.next_action='canonical'
            self._ask_fn(node)
            if node['response_type']!='display': return
            self.fn.record(node['id'],None,'provided')

    def _onboarding_answer(self, text, skipped=False):
        if self.objective != 'perspective': return False
        row=self._user(text,not skipped,'profile_selection',
                       evidence_status='interaction_only' if self.architecture_v2 else None)
        profile=explicit_profile(text)
        if profile is None:
            self._assistant('Please choose the perspective you want to use today: A. Citizen, B. Organisation or institution, or C. Technology expert or researcher. A profession alone does not select a perspective.','perspective')
            return True
        self.profile=profile;row['profile']=profile
        self.covered['perspective']=[row['id']]
        self._assistant(ACKNOWLEDGEMENTS[profile],act='profile_acknowledgement')
        if profile == 'citizen':
            if self.inference_configuration.get('studio_unified_citizen'):
                self.routing_events.append({'event':'unified_adaptive_citizen_methodology_selected',
                    'policy':'participant_led_context_sensitive', 'readiness_inferred':False})
            else:
                # Historical sessions retain the scale and context provenance
                # recorded by their original configuration.
                self.depth_selection={'depth':self.depth,'previous_depth':None,
                    'provenance':'application_default_no_prompt','evidence_id':None,
                    'source':None,'revision':self.revision,'readiness_inferred':False,
                    'displayed_to_participant':False,'earlier_added_probes_not_reasked':[]}
                self.depth_history.append(deepcopy(self.depth_selection))
                self.fn.record('citizen_duration',None,'not_applicable')
                self.routing_events.append({'event':'citizen_depth_defaulted_without_prompt',
                    'depth':self.depth,'readiness_inferred':False})
        self._route_fn()
        return True

    def _fn_topics(self, row, interpretation):
        # Naming no known drone uses is not evidence of a citizen concern.
        # Preserve concerns explicitly volunteered alongside that answer.
        if (self.profile == 'citizen'
                and self.objective in {'drone_uses', 'drone_other_uses'}
                and interpretation['answer_kind'] in {'no', 'uncertain', 'declined'}
                and not re.search(
                    r'\b(?:worr(?:y|ied)|concern(?:ed)?|fear|risk|'
                    r'problem|noise|privacy|fairness|wildlife|safety|'
                    r'impact|benefit|affect(?:ed|s)?|'
                    r'need to know|want to know|bother(?:ed|s)?)\b',
                    row['text'], re.I)):
            if interpretation.get('topics'):
                self.routing_events.append({
                    'event': 'unsupported_recognition_topic_ignored',
                    'objective_id': self.objective,
                    'evidence_id': row['id']
                })
            return
        stage=self.fn.stage_for(self.profile,self.depth,self.objective)
        spontaneous=self.objective in {'open_priorities','open_more','different_impacts','requirements_open'}
        self._recover_explicit_topics(row,interpretation)
        from .adaptive_interview import explicit_priority_commitment
        explicit_earlier=(explicit_priority_commitment(row['text']) and
                          any(e['goal']=='priorities' and e['quote'] in row['text']
                              for e in interpretation.get('coverage',[])))
        selecting=((self.objective=='priorities' or explicit_earlier)
                   and (self.fn.coverage.get('priorities',{}).get('status')=='explored'
                        or explicit_priority_commitment(row['text']))
                   and interpretation['answer_kind'] not in {'uncertain','declined'})
        interpreted_topics=list(interpretation.get('topics',[]))
        update=interpretation.get('priority_update','none')
        priority_topics=list(interpretation.get('priority_topics',[]))
        if update!='none' and interpretation.get('priority_quote') in row['text']:
            # Priority changes are a separate state transition from historical
            # concern extraction. The model proposes exact labels/quotes; the
            # validated original answer remains authoritative.
            interpreted_topics.extend(item for item in priority_topics
                if not any(item.get('topic','').casefold()==old.get('topic','').casefold()
                           for old in interpreted_topics))
        for item in interpreted_topics:
            topic=item.get('matches_topic') or item['topic'].strip()
            topic_type=item.get('topic_type','other')
            if topic_type=='other':
                topic_type=self._infer_topic_type(topic,item.get('quote',''),row['text'],self.objective)
            topic_identity=self._topic_identity(topic,item.get('quote',''))
            old=next((c for c in self.concerns if
                c['topic'].casefold()==topic.casefold() or
                (topic_identity and self._topic_identity(c['topic'])==topic_identity)),None)
            if old is None:
                old={'topic':topic,'kind':'emerging_topic','evidence_ids':[],
                     'spontaneously_raised':False,'suggested_by_interviewer':False,
                     'selected_priority':False,'explored':False,'priority':False,
                     'indicator_ids':[],'mapping_status':'not_mapped','interpretation_status':'unreviewed',
                     'topic_type':topic_type}
                self.concerns.append(old)
            old['evidence_ids']=list(dict.fromkeys(old['evidence_ids']+[row['id']]))
            if old.get('topic_type') in {None,'other'} and topic_type!='other':old['topic_type']=topic_type
            old['spontaneously_raised'] |= spontaneous
            old['suggested_by_interviewer'] |= self.objective=='suggested_topics'
            if selecting and update=='none' and len([c for c in self.concerns if c['selected_priority']])<3:
                old['selected_priority']=True;old['priority']=True
                if not any(p['topic']==topic for p in self.priorities):
                    self.priorities.append({'topic':topic,'evidence_id':row['id'],'text':row['text'],'origin':'respondent_selected'})
            if (stage or {}).get('id') not in {'context','recognition','awareness','topics'}:
                old['explored'] |= self.fn.coverage.get(self.objective,{}).get('status')=='explored'
            old['last_turn_id']=row['id']
            row['topic']=topic
        if update!='none' and priority_topics and interpretation.get('priority_quote') in row['text']:
            previous=[p['topic'] for p in self.priorities]
            proposed=[]
            for item in priority_topics:
                topic=item.get('matches_topic') or item['topic'].strip()
                concern=next((c for c in self.concerns if c['topic'].casefold()==topic.casefold()),None)
                if concern is None:
                    # The exact label/quote pair already passed the interpreter
                    # validator; retain the newly named participant concern.
                    concern={'topic':topic,'kind':'emerging_topic','evidence_ids':[],
                        'spontaneously_raised':False,'suggested_by_interviewer':False,
                        'selected_priority':False,'explored':False,'priority':False,
                        'indicator_ids':[],'mapping_status':'not_mapped','interpretation_status':'unreviewed'}
                    self.concerns.append(concern)
                concern['evidence_ids']=list(dict.fromkeys(concern['evidence_ids']+[row['id']]))
                if update=='remove':
                    continue
                if not any(p['topic'].casefold()==topic.casefold() for p in proposed):
                    proposed.append({'topic':topic,'evidence_id':row['id'],'text':row['text'],
                        'origin':'respondent_priority_revision'})
            if update=='replace':
                selected=proposed
            elif update=='add':
                selected=[*self.priorities,*[p for p in proposed if p['topic'].casefold() not in
                    {old['topic'].casefold() for old in self.priorities}]]
            else:  # explicit removal
                removed={item.get('matches_topic') or item['topic'].strip() for item in priority_topics}
                selected=[p for p in self.priorities if p['topic'] not in removed]
            selected=selected[:8]
            selected_names={p['topic'].casefold() for p in selected}
            for concern in self.concerns:
                if concern.get('selected_priority'):
                    concern['selected_priority']=concern['priority']=False
            for selected_item in selected:
                concern=next((c for c in self.concerns if c['topic'].casefold()==selected_item['topic'].casefold()),None)
                if concern:
                    concern['selected_priority']=concern['priority']=True
            self.priorities=selected
            self.priority_history.append({'action':update,'evidence_id':row['id'],
                'quote':interpretation['priority_quote'],'previous_topics':previous,
                'current_topics':[p['topic'] for p in selected],'revision':self.revision})

    @staticmethod
    def _topic_identity(topic, quote=''):
        """Collapse grounded wording variants for the same issue, not distinct issues."""
        label=(topic or '').casefold()
        if re.search(r'\bnoise\b',label):return 'noise'
        if re.search(r'\b(?:accountab\w*|responsib\w*)\b',label):return 'accountability'
        # Keep specifically named concerns distinct when one sentence names
        # several topics; sentence context must not collapse wildlife into
        # noise merely because both occur in the same quote.
        for distinct in ('wildlife','privacy','safety','fairness','landing','accessibility','cost'):
            if re.search(rf'\b{distinct}\b',label):return distinct
        text=(quote or '').casefold()
        if re.search(r'\bnoise\b',text) and not re.search(r'\b(?:accountab\w*|responsib\w*)\b',text):return 'noise'
        if re.search(r'\b(?:accountab\w*|responsib\w*)\b',text) and not re.search(r'\bnoise\b',text):return 'accountability'
        return None

    @staticmethod
    def _infer_topic_type(topic, quote, answer, objective):
        """Narrow semantic recovery for explicitly expressed topic types."""
        text=(quote or answer).casefold()
        if re.search(r'\b(?:concerned|worr(?:y|ied)|fear|afraid|risk|problem|oppose|against|bothered)\b',text):
            return 'concern'
        if objective in {'conditions','conditions_why','requirements_open','decisions_should'}:
            return 'proposal'
        if re.search(r'\b(?:benefit|helpful|useful|improv\w*|faster|better access)\b',text):
            return 'benefit'
        if '?' in text and re.search(r'\b(?:who|what|how|whether|which)\b',text):
            return 'question'
        return 'other'

    def _recover_explicit_topics(self, row, interpretation):
        """Supplement omitted model topics only from explicit, exact source spans.

        Concern cues recover concerns; imperative conditions are separately
        recorded as proposals. This is not a general keyword-to-concern map.
        """
        goal=self.objective;text=row['text'];items=interpretation.setdefault('topics',[])
        def add(label,quote,kind):
            label=' '.join(label.split()).strip(' ,.;:')
            quote=quote.strip()
            if not label or not quote or quote not in text:return
            identity=self._topic_identity(label,quote)
            if any((item.get('matches_topic') or item.get('topic','')).casefold()==label.casefold()
                   or item.get('quote')==quote
                   or (identity and self._topic_identity(item.get('matches_topic') or item.get('topic',''),item.get('quote',''))==identity)
                   for item in items):return
            items.append({'topic':label[:70],'quote':quote[:1800],
                'matches_topic':None,'topic_type':kind})
        if goal in {'open_priorities','open_more','different_impacts','requirements_open'}:
            for match in re.finditer(r'\b(?:concerned about|worried about|concern about|worry about|fear of)\s+([^.!?;]+)',text,re.I):
                tail=match.group(1)
                segments=re.split(r'\s+and\s+(?=(?:who\b|whether\b|how\b|the\s+responsib|accountab))',tail,flags=re.I)
                cursor=match.start(1)
                for segment in segments:
                    start=text.casefold().find(segment.casefold(),cursor)
                    if start<0:continue
                    end=start+len(segment);phrase=segment.strip(' ,')
                    quote=text[match.start():end]
                    label=('accountability' if re.search(r'accountab|responsib',phrase,re.I)
                           else ' '.join(re.findall(r"[\w'-]+",phrase)[:5]))
                    add(label,quote,'concern');cursor=end
        if goal in {'conditions','requirements_open','decisions_should'}:
            clauses=re.split(r',\s*|\s+and\s+(?=(?:show|compare|publish|explain|provide|require|ensure|establish|demonstrate)\b)',text,flags=re.I)
            for clause in clauses:
                match=re.match(r'\s*(show|compare|publish|explain|provide|require|ensure|establish|demonstrate)\s+(.+?)\s*$',clause,re.I)
                if not match:continue
                verb,obj=match.groups();obj=obj.strip(' .;')
                if not obj:continue
                label=('road options' if verb.casefold()=='compare' and re.search(r'road|transport|delivery',obj,re.I)
                       else ' '.join(re.findall(r"[\w'-]+",obj)[:5]))
                add(label,clause,'proposal')

    def _topic_disposition(self, row, interpretation):
        if self.profile!='citizen' or self.objective not in {'open_priorities','open_more','different_impacts','suggested_topics','priorities'}:return False
        intent=interpretation.get('topic_intent');quote=interpretation.get('topic_intent_quote','')
        if not intent or not quote or quote not in row['text']:return False
        if self.fn.coverage.get(self.objective,{}).get('status')!='explored':return False
        if intent in {'no_more','main_only'}:
            self.fn.facts['topic_scope_closed']=True
            self.fn.facts['topic_scope_evidence_id']=row['id']
            self.fn.record('open_more',row['id'],'explored')
        raised=self._raised_topics()
        if intent=='main_only' and len(raised)==1 and interpretation['answer_kind'] not in {'uncertain','declined'}:
            topic=raised[0];topic['selected_priority']=topic['priority']=True
            self.fn.record('priorities',row['id'],'explored')
            if not any(p['topic']==topic['topic'] for p in self.priorities):
                self.priorities.append({'topic':topic['topic'],'evidence_id':row['id'],'text':row['text'],'origin':'respondent_selected'})
        if intent=='suggestions':
            self.fn.facts['topic_scope_closed']=False
            self.fn.facts.pop('topic_scope_evidence_id',None)
            node=self.fn.current(self.profile,self.depth,'suggested_topics')
            if node and 'suggested_topics' not in self.fn.coverage:
                self._ask_fn(node)
                return True
        return False

    def _fn_turn(self, text, client, indicator_client=None, score_client=None, skipped=False, retry_row=None):
        node=self.fn.current(self.profile,self.depth,self.objective)
        if node and node['response_type']=='citizen_depth':
            self._duration_turn(text,skipped)
            return
        if node is None:
            self._route_fn(indicator_client,score_client)
            return
        if (self.architecture_v2 and not skipped and node['response_type'] not in
                {'city', 'opinion', 'citizen_depth'} and hasattr(client, 'natural_turn')):
            from .natural_turn import run_turn
            return run_turn(self, text, client, indicator_client, score_client, retry_row)
        row=retry_row or self._user(text,not skipped and node['response_type'] not in {'opinion','permission'} and node['id']!='area',
            'advance_request' if skipped and direct_intent(text)=='advance' else 'skip' if skipped else
            'opinion' if node['response_type']=='opinion' else 'answer')
        goal=node['id']
        result=None
        information_answered=False
        self._last_decision['fn_stage']=self.fn.stage_for(self.profile,self.depth,goal)['id']
        if skipped:
            self.fn.record(goal,row['id'],'declined','declined')
            if goal=='area':
                self.context['city']=None
                self.context['city_status']='withheld_or_uncertain'
        elif node['response_type']=='city':
            from .execution_trace import emit
            emit('route',data={'path':'admin','response_type':'city'},component='chat_session._fn_turn')
            unknown=withheld_area(text)
            self.context['city']=None if unknown else text.strip()
            self.context['city_status']='withheld_or_uncertain' if unknown else 'respondent_provided_unverified'
            row['context_fields']=['city']
            if self.architecture_v2:
                row['evidence_status']='interaction_only'
                row['interpretation_status']='administrative_context'
            self.fn.record(goal,row['id'],'unknown' if unknown else 'explored')
            self._last_decision['validated_context_facts']=[{'field':'city','evidence_id':row['id'],'status':self.context['city_status']}]
            self._last_decision['city_validation']={'accepted':True,'reason':'withheld_or_uncertain' if unknown else 'respondent_provided_unverified',
                'evidence_id':row['id'],'continuation_blocked':False}
            self._assistant('Thank you. We will keep the area general.' if unknown else
                'Thank you. I will use that city or urban area as the context for your answers.',act='city_acknowledgement')
        elif node['response_type']=='opinion':
            # This is administration of a separate opinion, not an inferred
            # readiness capability. It cannot nominate other goals or a score.
            self.fn.record(goal,row['id'],'unknown' if literal_answer(text)=='uncertain' else 'explored')
        else:
            # Exact explicit choices need no model. Qualified/nonliteral answers
            # use the same single inference that interprets and proposes wording.
            kind=(literal_answer(text) if node['response_type'] in {'yes_no','permission'} else None)
            if self._model_led_active():kind=None
            if self.profile=='citizen' and goal=='drone_explanation':
                action=educational_choice(text)
                if action in {'explain','skip_explanation'}:kind='yes' if action=='explain' else 'no'
            result=None
            if kind is not None:
                self.fn.record(goal,row['id'],'unknown' if kind=='uncertain' else 'explored',kind)
            else:
                try:
                    request=self._request(text)
                    result=self._generate(client,request)
                    if result.get('_quality_issues'):
                        self.routing_events.append({'event':'question_fallback','issues':result['_quality_issues'],'evidence_id':row['id']})
                    interpretation=result.get('interpretation')
                    if not interpretation: raise AssessmentError('Grounded interpretation unavailable.',code='evidence',field='interpretation')
                    if result.get('_priority_annotation_missing'):
                        # The original answer remains evidence, but incomplete
                        # priority extraction must not silently mark every
                        # named issue as selected. Ask once in ordinary chat.
                        interpretation['coverage']=[entry for entry in interpretation['coverage']
                            if entry.get('goal')!=goal]
                        interpretation['action']='clarify'
                        result['message']=("To make sure I understood your choice, which issue or issues would you like us to focus on first? "
                            "You can choose one, a few, or say you do not want to select any.")
                        self.fn.coverage.pop(goal,None)
                        self.routing_events.append({'event':'priority_annotation_clarification',
                            'evidence_id':row['id'],'reason':'grounded_topic_annotation_missing'})
                    # Preserve explicit uncertainty in the respondent's own
                    # wording when the model labels a qualified answer too
                    # strongly. This affects evidence status, never readiness.
                    from .fn_interview import explicit_answer_uncertainty
                    explicit_uncertainty=explicit_answer_uncertainty(row['text'])
                    if explicit_uncertainty:
                        interpretation['answer_kind']=explicit_uncertainty
                        for entry in interpretation.get('coverage',[]):
                            if entry['goal']==goal:
                                entry['answer_kind']=explicit_uncertainty
                                entry['status']='unknown' if explicit_uncertainty=='uncertain' else 'explored'
                        if node['response_type'] in {'yes_no','permission'}:
                            interpretation['answer_polarity']=explicit_uncertainty
                    if self.profile=='citizen' and goal=='drone_recognition':
                        from .fn_interview import explicit_unknown_drone_description
                        if explicit_unknown_drone_description(row['text']):
                            interpretation['answer_kind']='uncertain'
                            interpretation['action']='advance'
                            interpretation['current_goal_addressed']=True
                            recognition_entries=[entry for entry in interpretation['coverage']
                                if entry['goal']==goal]
                            if not recognition_entries:
                                interpretation['coverage'].append({'goal':goal,'evidence_id':row['id'],
                                    'quote':row['text'],'status':'unknown','answer_kind':'uncertain'})
                            for entry in recognition_entries:
                                entry['answer_kind']='uncertain';entry['status']='unknown'
                    if (self.profile=='citizen' and goal=='drone_recognition'
                            and interpretation.get('answer_kind') in {'no','uncertain','declined'}):
                        # A negative recognition response must enter FN's
                        # optional explanation branch before later knowledge
                        # or healthcare-awareness questions are considered.
                        interpretation['next_goal_id']='drone_explanation'
                        interpretation['action']='advance'
                        result['message']=self.fn.current(self.profile,self.depth,'drone_explanation')['canonical_question']
                    if goal=='local_awareness':
                        from .fn_interview import tentative_local_operation_report
                        if tentative_local_operation_report(row['text']):
                            # Keep a tentative report distinct from a verified
                            # operation while preserving FN's basis follow-up.
                            interpretation['answer_polarity']='partial'
                            interpretation['answer_kind']='partial'
                            for entry in interpretation.get('coverage',[]):
                                if entry['goal']=='local_awareness':
                                    entry['answer_kind']='partial';entry['status']='explored'
                            self.routing_events.append({'event':'tentative_local_basis_followup',
                                'evidence_id':row['id'],'verified_local_operation':False})
                    self.failed_turn_id=None
                    for entry in interpretation['coverage']:
                        if self._model_led_active() and entry['goal'] != goal:
                            covered_node=self.fn.current(self.profile,self.depth,entry['goal'])
                            if not covered_node or not self.fn.applicable(covered_node,self.concerns):
                                self.routing_events.append({'event':'model_led_coverage_rejected',
                                    'goal':entry['goal'],'evidence_id':row['id'],'reason':'not_applicable'})
                                continue
                        from .adaptive_interview import explicit_priority_commitment
                        if entry['goal']=='priorities' and goal!='priorities' and not explicit_priority_commitment(row['text']):
                            continue
                        self.fn.record(entry['goal'],entry['evidence_id'],entry['status'],entry['answer_kind'])
                        self.covered[entry['goal']]=list(self.fn.coverage[entry['goal']]['evidence_ids'])
                    # Limited, grounded reuse of clear baseline knowledge.
                    # No numerical readiness inference and no invented quotations.
                    from .adaptive_interview import enabled as adaptive_enabled, supplementary_recognition_coverage
                    if ((self._model_led_active() or adaptive_enabled())
                            and self.fn.coverage.get(goal,{}).get('status')=='explored'):
                        for extra_goal, extra_kind in supplementary_recognition_coverage(
                                self.profile, goal, row['text'], interpretation['answer_kind'], self.exposures):
                            if extra_goal not in self.fn.coverage and self.fn.current(self.profile,self.depth,extra_goal):
                                self.fn.record(extra_goal,row['id'],'explored',extra_kind)
                                self.covered[extra_goal]=[row['id']]
                                self.routing_events.append({'event':'explicit_prior_evidence_reused',
                                    'goal':extra_goal,'evidence_id':row['id'],'readiness_inferred':False})
                    if goal in self.fn.coverage and node['response_type'] in {'yes_no','permission'}:
                        polarity=interpretation.get('answer_polarity')
                        if polarity not in {'yes','no','uncertain','partial'}:
                            polarity=(interpretation['answer_kind'] if interpretation['answer_kind']
                                      in {'yes','no','uncertain','partial'} else 'uncertain')
                        # Conditional routing uses proposition polarity while
                        # the evidence annotation keeps answer richness intact.
                        self.fn.facts[goal]=polarity
                        self.fn.facts[goal+'_evidence_kind']=interpretation['answer_kind']
                    accepted=self._apply_context_facts(result,text,row['id'])
                    self._last_decision['validated_context_facts']=accepted
                    self._fn_topics(row,interpretation)
                    if self._topic_disposition(row,interpretation):return
                    if self.profile=='organisational' and goal in {'remit','outside_remit'} and interpretation.get('scope_disposition')=='outside_remit':
                        self.context['scope_status']='outside_remit'
                        self.partial=True
                        self.stop_reason='outside_organisation_remit'
                        self._assistant('This service falls outside the responsibilities you described. I will not assess your organisation against those activities.',act='scope_clarification')
                        self._report(indicator_client,score_client)
                        return
                    if goal=='priorities' and len(interpretation['topics'])>3:
                        self.fn.coverage.pop(goal,None)
                        self.fn.followups[goal]=self.fn.followups.get(goal,0)+1
                        if self.fn.followups[goal]<=1:
                            self._assistant('I noted those issues. Which two or three would you most like us to focus on?',goal)
                            return
                        self.fn.record(goal,row['id'],'unknown','uncertain')
                    for boundary in interpretation.get('boundary_goals',[]):
                        if boundary not in self.fn.boundary_uncertainty and self.fn.boundary_probes<2:
                            self.fn.boundary_uncertainty.append(boundary);self.fn.boundary_probes+=1
                    self.annotations.append({'evidence_id':row['id'],'indicator_ids':result['indicator_ids'],
                        'answer_kind':interpretation['answer_kind'],
                        'goal_evidence':[{key:value for key,value in entry.items() if key!='quote'} for entry in interpretation['coverage']],
                        'dialogue_act':result['act'],'covered_objectives':[e['goal'] for e in interpretation['coverage']],
                        'quote':None,'status':'interpretation_unreviewed','revision':self.revision})
                    self._last_decision.update({key:deepcopy(result.get(key)) for key in ('proposed_action','act','topic','justification','evidence_ids','source_ids','uncertainty')})
                    self._last_decision['next_goal_id']=interpretation.get('next_goal_id')
                    self._last_decision['question_purpose']=interpretation.get('question_purpose','')
                    self._last_decision['validated_action']=interpretation['action']
                    self._last_decision['model_led_plan_rejected']=result.get('_model_led_plan_rejected')
                    self._last_decision['rejected_optional_annotations']=result.get('_annotation_warnings',[])
                    self._last_decision['fn_coverage']=[{k:v for k,v in e.items() if k!='quote'} for e in interpretation['coverage']]
                    information_request=interpretation.get('information_request')
                    if result['act']=='explanation_offer' and not information_request:
                        # FN's optional offer remains available when the person
                        # has not asked for an explanation themselves.
                        passage=next((p for p in request.get('retrieved_context',{}).get('passages',[])
                                      if p['id'] in result['source_ids']),None)
                        self.pending_explanation={'goal':goal,'text':passage['text'] if passage else
                            'A drone is an aircraft that can fly without a pilot sitting inside it. Drones can have different sizes and can be used for many different purposes.',
                            'source':deepcopy(passage.get('source',{})) if passage else deepcopy(self._rubric()['source'])}
                        self._assistant('Would a short explanation be helpful before we continue?',goal,'explanation_permission')
                        return
                    if (self.profile=='citizen' and goal in {'drone_recognition','drone_description'}
                            and information_request=='drone_definition'):
                        # Record exposure only. The definition does not become
                        # prior recognition or respondent knowledge.
                        if 'drone_explanation' not in self.fn.coverage:
                            self.fn.record('drone_explanation',row['id'],'provided','provided')
                        if (goal=='drone_recognition' and interpretation['answer_kind'] in {'no','uncertain','partial'}
                                and 'drone_description' not in self.fn.coverage):
                            # The request follows an explicit inability/uncertainty
                            # to describe the concept. Record that boundary as
                            # unknown; do not ask the participant to reproduce
                            # wording the chatbot just supplied.
                            self.fn.record('drone_description',row['id'],'unknown','uncertain')
                    information_answered=self._respond_to_information_need(
                        text,result,row,goal,request.get('retrieved_context',{}))
                    if information_answered:
                        if self.profile=='citizen' and goal in {'drone_recognition','drone_description'} and 'drone_explanation' not in self.fn.coverage:
                            self.fn.record('drone_explanation',row['id'],'provided','provided')
                        self._last_decision.update(accepted_action='provide_information',
                            postcondition={'exposure_recorded':True,'exposure_id':self.exposures[-1]['id'],
                                           'prior_knowledge':False,
                                           'participant_text_from_source':self.exposures[-1].get('source_id')})
                    if (goal not in self.fn.coverage and self.fn.strategy=='model_led_fn'
                            and information_answered and (result.get('_quality_issues')
                            or result.get('_model_led_plan_rejected'))):
                        # Keep the answer and explanation, acknowledge that this
                        # objective remains unresolved, and move through the
                        # bounded FN bridge instead of repeating its canonical
                        # question after a rejected model proposal.
                        self.fn.record(goal,row['id'],'unresolved','uncertain')
                        self._last_decision['answered_information_without_valid_question']=True
                        self._model_led_route(result,indicator_client,score_client)
                        return
                    if goal not in self.fn.coverage:
                        count=self.fn.followups.get(goal,0)
                        if count<1:
                            self.fn.followups[goal]=count+1;self.fn.next_action=interpretation['action']
                            if result.get('_model_led_plan_rejected'):
                                self.routing_events.append({'event':'model_led_proposal_rejected',
                                    'reason':'question_plan_rejected_after_retry','objective_id':goal})
                            self._assistant(self._fallback_question(text) if result.get('_quality_issues')
                                or result.get('_model_led_plan_rejected') else result['message'],goal)
                            return
                        self.fn.record(goal,row['id'],'unresolved','uncertain')
                except (AssessmentError,httpx.HTTPError,ValueError) as exc:
                    code=getattr(exc,'code','model_failure')
                    category='action_contract' if code=='schema' else 'context_budget' if code=='budget' else 'interpretation_unavailable'
                    field=getattr(exc,'field',None)
                    self.failures.append({'stage':'chat_turn','code':code,'category':category,'field':field,'revision':self.revision,
                        'inference_started':bool(getattr(client,'last_metrics',{}).get('generation_calls')),
                        'privacy_entities':list(getattr(exc,'entity_types',())),
                        'privacy_field_paths':[f.get('field_path','root') for f in getattr(exc,'findings',())],
                        'validation_fields':deepcopy(getattr(exc,'validation_fields',[]))})
                    if (self._model_led_active() and code=='eligibility' and field=='message'
                            and self.profile and row.get('evidence_status')=='respondent_provided'):
                        # The bounded wording retry has already failed. Keep the
                        # original answer, leave this FN objective explicitly
                        # unresolved, answer only a detectable direct request,
                        # then use one registered bridge to a different goal.
                        self._respond_to_information_need(text,{},row,goal,{})
                        if goal not in self.fn.coverage:
                            self.fn.record(goal,row['id'],'unresolved','uncertain')
                        nodes=self.fn.nodes(self.profile,self.depth)
                        current_index=next((i for i,node in enumerate(nodes) if node['id']==goal),-1)
                        remaining=set(self.fn.model_led_gaps(self.profile,self.depth,self.concerns))
                        next_goal=next((node['id'] for node in nodes[current_index+1:]
                            if node['id'] in remaining and self.fn.applicable(node,self.concerns)),None)
                        bridge=self.fn.current(self.profile,self.depth,next_goal) if next_goal else None
                        self.failed_turn_id=None
                        self._last_decision.update(fallback_used=True,error=code,
                            accepted_action='bounded_question_recovery',failed_objective=goal,
                            recovered_to_objective=next_goal,answer_retained=True,
                            failed_goal_status='unresolved')
                        self.routing_events.append({'event':'model_question_recovered',
                            'failed_objective':goal,'recovered_to_objective':next_goal,
                            'answer_evidence_id':row['id'],'failed_goal_status':'unresolved'})
                        if bridge:
                            self.fn.next_action='bounded_methodology_bridge'
                            self._ask_fn(bridge,act='authored_fallback')
                        else:
                            self.partial=True
                            self.finish('model_question_unavailable_partial')
                        return
                    _log.warning('chat_interpretation_failure code=%s field=%s goal=%s',code,field,goal)
                    self._last_decision.update(fallback_used=True,error=code,accepted_action='answer_processing_failed')
                    self.failed_turn_id=row['id']
                    if code=='budget' and getattr(exc,'field',None)!='prompt_context':
                        self.partial=True
                        self.finish('call_or_context_budget_partial')
                        return
                    message=('I could not prepare the next reply just now, but your answer is saved. '
                        'You do not need to retype or reword it. Try once more in a moment, or pause or end the conversation.')
                    self._assistant(message,goal,'failure')
                    return
            field=node.get('context_field')
            if field and not self.context.get(field) and not withheld_area(text) and self.fn.coverage.get(goal,{}).get('status')=='explored':
                self.context[field]=text;row.setdefault('context_fields',[]).append(field)
                self.context['scope_status']='respondent_described'
            if goal=='technical_object':
                obj=self.context['technical_object']
                # The FN worked-example aircraft noise question is optional.
                # Do not apply its aircraft wording to an explicitly separate
                # component. This is applicability, never a maturity judgment.
                self.fn.facts['aircraft_scope']=bool(re.search(r'\b(?:aircraft|multicopter|drone)\b',obj,re.I)
                    and not re.search(r'\bnot (?:the |an |a )?(?:aircraft|drone)|\b(?:component|subsystem)\b',obj,re.I))
            if node['response_type']=='permission' and self.fn.facts.get(goal)=='yes':
                explanation=node.get('explanation') or ('Some drones or other aircraft can create strong air movement when taking off or landing. This can matter when deciding how close people, objects or buildings can safely be to the take-off and landing area.' if goal=='air_explanation' else 'A drone is an aircraft that can fly without a pilot sitting inside it. Drones can be different sizes and can be used for many different purposes.')
                self._assistant(explanation,act='supplied_information')
                self.exposures.append({'id':f'x{len(self.exposures)+1}','kind':'FN_explanation','text':explanation,
                    'source':deepcopy(self._rubric()['source']),'prior_knowledge':False,'revision':self.revision})
        if goal in self.fn.coverage:self.covered[goal]=list(self.fn.coverage[goal]['evidence_ids'])
        from .adaptive_interview import enabled, adaptive_goal
        if (enabled() and result is not None and goal in self.fn.coverage
                and adaptive_goal(node) and goal!='priorities'
                and interpretation.get('action')=='follow_up'
                and not result.get('_quality_issues') and result.get('message','').count('?')==1
                and self.fn.followups.get(goal,0)<1
                and (self.depth == 'adaptive' or self.adaptive_probes < (3 if self.depth=='short' else 7))):
            self.fn.followups[goal]=self.fn.followups.get(goal,0)+1
            self.adaptive_probes+=1
            if not information_answered:
                self._respond_to_information_need(text,result,row,goal,request.get('retrieved_context',{}))
            self._assistant(result['message'],goal,act='question')
            self.messages[-1]['source']={**deepcopy(self._rubric()['source']),
                'locator':node['source_locator'],'specification_version':self.fn.version,
                'wording':'LLM_contextual_probe_pending_review'}
            self.routing_events.append({'event':'adaptive_probe','objective_id':goal})
            return
        if result is not None and self._model_led_active():
            self._model_led_route(result,indicator_client,score_client)
        else:
            self._route_fn(indicator_client,score_client)
        if result is not None:
            if not self._model_led_active():
                self._adapt_next_fn_question(client,text)

    def _correction_target(self, text):
        cues = {
            'area': r'\b(?:city|area|locality)\b', 'perspective': r'\b(?:perspective|profile)\b',
            'technical_role': r'\btechnical role\b',
            'scope': r'\b(?:object|system|subsystem|component|responsibilit|unit|organisation|organization)\b'
        }
        matched = [objective for objective, pattern in cues.items() if re.search(pattern, text, re.I)]
        field_names={'area':{'city'},'perspective':{'perspective'},
                     'technical_role':{'technical_role'},
                     'scope':{'organisation_or_unit','responsibilities','technical_object',
                              'object_version','intended_environment','expertise'}}
        # Context choices such as a city are intentionally interaction-only,
        # so they cannot be found through active_evidence(). Corrections must
        # still target the original respondent message that established them.
        rows=[m for m in self.messages if m.get('role')=='respondent' and m.get('active',True)
              and (m.get('objective_id') in matched or any(
                  field in m.get('context_fields',[]) for objective in matched
                  for field in field_names.get(objective,set())))]
        return rows[-1] if len(matched) == 1 and rows else None

    def _apply_correction(self, target, text):
        row = self._user(text, True, 'correction')
        if self.architecture_v2:
            row['evidence_status'] = 'candidate_unreviewed'
            row['interpretation_status'] = 'awaiting_assessment_review'
            row.pop('objective_id', None)
        else:
            row['objective_id'] = target.get('objective_id')
        for key, value in list(self.context.items()):
            if key not in {'city','organisation_or_unit','responsibilities','technical_object','object_version','intended_environment','technical_role','expertise'}: continue
            if isinstance(value, str) and value and value in target['text']:
                self.context[key] = None if key == 'city' else ''
        if target.get('objective_id')=='area' or 'city' in target.get('context_fields',[]):
            self.context['city'] = None if withheld_area(text) else text
            self.context['city_status'] = 'withheld_or_uncertain' if withheld_area(text) else 'respondent_provided_unverified'
        if target.get('objective_id') in {'organisation_context','technical_role'}:
            field = 'organisation_or_unit' if target.get('objective_id')=='organisation_context' else 'technical_role'
            self.context[field] = '' if withheld_area(text) else text
            row['context_fields'] = [field]
        target['active'] = False
        row['supersedes'] = target['id']
        for objective in list(self.covered):
            if target['id'] in self.covered[objective]: del self.covered[objective]
        self.pending_correction = None
        self._invalidate('Respondent corrected evidence')
        # Administrative choices and permission/skip decisions support routing,
        # while remaining excluded from readiness evidence.
        self.fn.invalidate({m['id'] for m in self.messages if m['role']=='respondent' and m['active']})
        for concern in self.concerns:
            if target['id'] in concern['evidence_ids']:
                concern['evidence_ids']=[i for i in concern['evidence_ids'] if i!=target['id']]
                concern['selected_priority']=False;concern['priority']=False;concern['explored']=False
        self.priorities=[p for p in self.priorities if p['evidence_id']!=target['id']]
        if self.architecture_v2:
            for field, evidence_id in list(self.context.get('scope_evidence_ids', {}).items()):
                ids=evidence_id if isinstance(evidence_id,list) else [evidence_id]
                if target['id'] in ids:
                    self.context.get('scope_evidence_ids', {}).pop(field, None)
                    self.context[field] = ''
            self.assessment_evidence_review = None
            self._assistant('Your correction is recorded. I will use the corrected words from here.', act='correction')
            return
        if target.get('objective_id') in {'perspective','scope','technical_object'}:
            row['evidence_status'] = 'scope_change_unresolved'
            self.stage = 'scope_change'
            self._assistant('This changes the assessed perspective or object. Download this record, then use New conversation so incompatible scopes remain separate.', act='scope_clarification')
        elif self.stage == 'summary':
            self._assistant('Your corrected words are in the summary. You can make another correction or continue to the next step.', act='summary')
        elif self.stage in {'review','review_addition'}:
            self.stage='review_addition'
            self.participant_review=self.participant_review or {'text':text,'response_id':row['id'],
                'status':'pending_after_new_evidence','validation':'correction_pending','independent_validation':False,
                'preferred_level':None,'model_result_revision':self.initial_results[-1]['revision'] if self.initial_results else None}
            self.review_step='correction'
            self._assistant('Your correction is recorded. The initial result is preserved for review and is no longer a current judgment of the corrected evidence. No reassessment is automatic. You can finish reviewing whenever you are ready.',act='review_recorded')
        else:
            self._assistant('Your correction is recorded. I will revisit any evidence goals that depended on the replaced answer.',act='correction')
            if target.get('objective_id')=='area': self.fn.record('area',row['id'],'unknown' if self.context['city'] is None else 'explored')
            self._route_fn()

    def _summary(self):
        """Legacy summary for the controller-led interview; minimal flow uses chat history."""
        if self.architecture_v2:
            return []
        originals = [m for m in self.active_evidence()
                     if m.get('objective_id') not in {'perspective','area','citizen_duration'}
                     and not (m.get('context_fields') and 'city' in m.get('context_fields',[]))]
        groups = {}
        for message in originals:
            if message.get('objective_id')=='perspective':
                key='perspective'
            elif 'city' in message.get('context_fields',[]) or message.get('objective_id')=='area':
                key='area'
            elif message.get('context_fields'):
                key='scope'
            elif message.get('act')=='opinion':
                key='opinion'
            else:
                key='topic:'+str(message.get('topic') or message['id'])
            if key!='opinion': groups[key]=message
            if re.search(r"not sure|don't know|do not know|unknown|uncertain|no opportunity",message['text'],re.I):
                groups['uncertainty']=message
        priority_ids = [row['evidence_id'] for row in self.priorities[:3]]
        selected={};size=0
        ordered = [groups[key] for key in ('perspective','area','scope') if key in groups]
        ordered += [next((m for m in originals if m['id']==eid),None) for eid in priority_ids]
        ordered += [groups[key] for key in groups if key.startswith('topic:') or key=='uncertainty']
        for message in ordered:
            if message and message['id'] not in selected and len(selected)<8 and size+len(message['text'])<=3200:
                selected[message['id']]=message;size+=len(message['text'])
        return [{'evidence_id':m['id'],'quote':m['text'],'objective_id':m.get('objective_id'),'topic':m.get('topic')}
                for m in originals if m['id'] in selected]

    def finish(self, reason='respondent_finish', score_client=None):
        # The accepted interview is handed to the queued assessment stage
        # directly. The API worker durably checkpoints this state before any
        # evidence-review or scoring request is made.
        self.pending_comparison = None
        if reason=='model_led_conclusion' and len(self.messages)>=3:
            prior,answer=self.messages[-3:-1]
            offered_stop=(prior.get('role')=='assistant' and bool(re.search(
                r'\b(?:would you (?:prefer|like)|do you want) to\s+(?:end|finish|stop)|shall we\s+(?:end|finish|stop)\b',
                prior.get('text',''),re.I)))
            confirmed_stop=(answer.get('role')=='respondent' and bool(re.fullmatch(
                r'(?:yes|yes please|please do|that would be good|okay|ok|sure)[.! ]*',
                answer.get('text','').strip(),re.I)))
            if offered_stop and confirmed_stop:
                reason='respondent_finish_partial'
                self.partial=True
        self.stop_reason = reason
        self.interview_termination_reason = reason
        self.participant_review_completed = False
        if not self.architecture_v2:
            self.stage='summary'
            self._assistant('Thank you for sharing your views. I will now use your answers to prepare your provisional readiness assessment. You can still clarify or correct a point if needed.',act='summary')
            return
        self.pending_correction = None
        self.failed_turn_id = None
        if not self.profile:
            self.stage='ended'
            self._assistant(self._localized('We can stop here. A readiness assessment was not started because a perspective was not established.',
                'Μπορούμε να σταματήσουμε εδώ. Δεν ξεκίνησε αξιολόγηση ετοιμότητας, επειδή δεν είχε προσδιοριστεί η οπτική.'),act='end')
            return
        self.stage = 'assessment_pending'
        self._assistant(self._localized(
            'Thank you for sharing your views. I will now use your answers to prepare your provisional readiness assessment.',
            'Ευχαριστώ που μοιραστήκατε τις απόψεις σας. Θα χρησιμοποιήσω τώρα τις απαντήσεις σας για να ετοιμάσω την προσωρινή αξιολόγηση ετοιμότητας.'),
            act='assessment_handoff')

    def retry_assessment(self, indicator_client=None, score_client=None):
        """Retry only unavailable assessment stages for this owner-bound session."""
        if (not self.architecture_v2 or self.withdrawn
                or self.stage not in {'assessment_pending','summary','review','review_addition'} or not self.profile):
            raise ValueError('assessment retry is unavailable for this session state')
        previous=deepcopy(self.suggestion)
        if self.stage=='assessment_pending':
            self._report(indicator_client,score_client,append_completion=False)
            return
        retryable=(bool(previous and previous.get('status')=='unavailable')
            or (self.assessment_evidence_review or {}).get('status')=='unavailable'
            or any(row.get('status')=='unavailable' for row in self.indicator_results))
        if not retryable:
            raise ValueError('there is no unavailable assessment stage to retry')
        if previous and previous.get('status')=='unavailable':
            self.initial_results.append({'suggestion':previous,'indicator_results':deepcopy(self.indicator_results),
                'reason':'assessment_only_retry','revision':previous.get('revision',self.revision),
                'invalidated_at_revision':self.revision})
        self._report(indicator_client,score_client,retry_unavailable=True,append_completion=False)

    def assessment_retry_available(self):
        """Whether an owner-bound retry can resume an interrupted assessment."""
        if not self.architecture_v2 or self.withdrawn or not self.profile:
            return False
        if self.stage=='assessment_pending':
            return True
        if self.stage not in {'summary','review','review_addition'}:
            return False
        return (bool(self.suggestion and self.suggestion.get('status')=='unavailable')
            or (self.assessment_evidence_review or {}).get('status')=='unavailable'
            or any(row.get('status')=='unavailable' for row in self.indicator_results))

    def record_assessment_retry_request(self, text):
        """Record an owner-initiated retry as operational interaction, never evidence."""
        if not self.assessment_retry_available():
            raise ValueError('Assessment retry is unavailable for this session state.')
        value=str(text or '').strip()
        if value:
            self.revision+=1
            self._user(value,False,'assessment_retry_request',evidence_status='interaction_only')

    def record_reviewer_feedback(self, text=''):
        """Store optional UX feedback separately from respondent evidence and scoring."""
        if self.stage != 'ended' or not self.participant_review:
            raise ValueError('feedback is available only after respondent review')
        if self.reviewer_feedback is not None:
            raise ValueError('feedback has already been recorded')
        value=(text or '').strip()
        if value:
            require_safe_data({'text':value}, screening_receipts=self._screening_receipts)
        self.reviewer_feedback={'text':value,'provided':bool(value),'evidence':False,
                                'training_eligible':False,'readiness_revision':self.revision}

    def record_question_feedback(self, question_id, text):
        """Store or clear feedback against an immutable displayed-message ID."""
        message_id=question_id if isinstance(question_id,str) else f'm{question_id}'
        message=next((m for m in self.messages if m.get('id')==message_id),None)
        number=question_feedback_number(self.messages,message_id)
        if not message or not question_feedback_eligible(message) or number is None:
            raise ValueError('feedback must reference a displayed interview question')
        value=(text or '').strip()
        if not value:
            self.question_feedback.pop(message_id,None)
            return
        require_safe_data({'text':value}, screening_receipts=self._screening_receipts)
        self.question_feedback[message_id]={'question_number':number,'text':value,
            'provided':True,'evidence':False,'readiness_evidence':False,
            'training_eligible':False}

    def _indicator_report(self, client):
        """At most two scoped matches, never fifteen calls per turn or score averaging."""
        self.indicator_results = []
        if client is None or not self.profile: return
        if self.context['scope_status']=='outside_remit':return
        from .indicator_client import validate_match
        scope = {**self.context, 'response_profile': self.profile, 'context': 'healthcare_drone_conversation',
                 'use_case': 'Healthcare drones in general'}
        if self.profile == 'technical' and not scope['technical_object']: return
        if self.profile == 'organisational' and not (scope['organisation_or_unit'] and scope['responsibilities']): return
        original = {m['id']: m for m in self.active_evidence()}
        candidates = list(dict.fromkeys(i for a in self.annotations if a['evidence_id'] in original for i in a['indicator_ids']))[:2]
        # Include ALL active scoped originals, including contradictory/correcting ones.
        # If the full evidence cannot fit, abstain rather than hide omitted context.
        for indicator_id in candidates:
            if not self._call_limit_allows(): break
            row = {'indicator_id': indicator_id, 'profile': self.profile, 'scope': deepcopy(scope),
                   'evidence_revision': self.revision, 'participant_reviewed': False,
                   'policy_version': POLICY, 'evidence_contract':'respondent_provided',
                   'bank_version':self.bank.get('bank_version'), 'source':deepcopy(self.bank['source']),
                   'review_status': 'unreviewed', 'generic_result_validation': False}
            if sum(len(m['text']) for m in original.values()) > 4800:
                row.update(status='insufficient_evidence', reason='Complete scoped evidence exceeds the bounded reporting request; nothing was silently omitted.')
                self.indicator_results.append(row); continue
            evidence = [{'evidence_id': m['id'], 'answer': m['text'], 'question': m['objective_id'],
                         'observations': [], 'active': True, 'evidence_status': 'respondent_provided',
                         'scope': scope} for m in original.values()]
            scale = [s for s in self.bank['statements'] if s['indicator_id']==indicator_id and s['profile']==self.profile]
            indicator = next(i for i in self.bank['indicators'] if i['id']==indicator_id)
            started = time.monotonic()
            try:
                value = client.match(indicator, scope, scale, evidence, evidence_contract='respondent_provided')
                value = validate_match(value, scale, evidence, scope, 'respondent_provided')
                value['statement']=deepcopy(next((s for s in scale if s['id']==value['selected_statement_id']),None))
                row.update(status='suggested' if value['selected_statement_id'] else 'abstained', tool=value)
            except (AssessmentError, httpx.HTTPError, ValueError) as exc:
                code = getattr(exc, 'code', 'model_failure')
                row.update(status='unavailable', reason=code)
                diagnostics = getattr(client, 'last_diagnostics', [])
                last = diagnostics[-1] if diagnostics else {}
                self.failures.append({'stage':'indicator_projection','category':'model_schema' if code=='schema' else 'evidence_integrity' if code=='evidence' else 'model_transport',
                    'code':code,'indicator_id':indicator_id,
                    'attempts':sum(1 for d in diagnostics if d.get('stage')=='indicator_match' and 'attempt' in d),
                    'generation_calls':getattr(client,'last_metrics',{}).get('generation_calls'),
                    'transport_attempts':sum(1 for d in diagnostics if 'transport_attempt' in d),
                    'validation_field':getattr(exc,'field',None) or last.get('validation_field'),
                    'completion_status':last.get('completion_status')})
                if last.get('validation_fields'):
                    self.failures[-1]['validation_errors'] = deepcopy(last['validation_fields'])
            finally:
                count = getattr(client, 'last_metrics', {}).get('generation_calls')
                elapsed=round(time.monotonic()-started,3)
                self.calls += count if count is not None else 1
                self._last_decision['model_calls']=self._last_decision.get('model_calls',0)+(count if count is not None else 1)
                self._last_decision['latency_seconds']=round(self._last_decision.get('latency_seconds',0)+elapsed,3)
                self.metrics.append({'generation_calls': count, 'wall_seconds': elapsed,
                                     'generated_tokens':getattr(client,'last_metrics',{}).get('generated_tokens'),
                                     'generation_http_seconds':getattr(client,'last_metrics',{}).get('generation_http_seconds'),
                                     'model_wait_seconds':getattr(client,'last_metrics',{}).get('model_wait_seconds'),
                                     'report_indicator_id': indicator_id, 'considered_evidence_ids': list(original)})
            self.indicator_results.append(row)

    def _project_concerns(self):
        """Run the bounded deterministic projection once, outside the interview UI."""
        from .indicator_projection import project_concerns
        try:
            active=[m for m in self.active_evidence() if m.get('evidence_status')=='respondent_provided']
            self.concern_projection=project_concerns(self.concerns,active,self.bank)
        except (KeyError,TypeError,ValueError):
            self.concern_projection={'status':'unavailable','version':1,
                'results':[],'reason':'The evidence-linked concern projection could not be validated.'}

    def _has_model_score(self):
        result=self.suggestion or {}
        return (result.get('status')=='suggested' and type(result.get('level')) is int
                and 1<=result['level']<=9 and bool(result.get('anchor_id')))

    def _has_numeric_result(self):
        if self._has_model_score():return True
        estimate=(self.suggestion or {}).get('model_estimate') or {}
        return (type(estimate.get('level')) is int and 1<=estimate['level']<=9
                and bool(estimate.get('anchor_id')))

    def _unvalidated_model_estimate(self, diagnostics, scale, originals, validation_field):
        """Retain a source-bound model anchor after a structured scoring rejection.

        This is a clearly labelled suggestion, never the validated assessment.
        Python resolves the registered anchor and exact active answers; it does
        not repair or invent the model's substantive level judgment. The
        participant-facing warning preserves any model uncertainty flags.
        """
        if validation_field not in {'boundary','alternative_anchor_id','citations',
                                     'selected_anchor_id','explanation','consistency_check'}:
            return None
        if not isinstance(diagnostics,dict):
            return None
        anchor_id=diagnostics.get('model_proposed_anchor_id')
        anchor=next((row for row in (scale or {}).get('anchors',[])
                     if row.get('id')==anchor_id and type(row.get('level')) is int
                     and 1<=row['level']<=9),None)
        refs=diagnostics.get('model_proposed_citations')
        if not anchor or not isinstance(refs,list) or not refs:
            return None
        active={row['id']:row for row in originals if row.get('id') and row.get('text')}
        evidence_ids=[]
        for citation in refs:
            evidence_id=citation.get('evidence_id') if isinstance(citation,dict) else None
            if not isinstance(evidence_id,str) or evidence_id not in active:
                return None
            if evidence_id not in evidence_ids:
                evidence_ids.append(evidence_id)
        if not evidence_ids:
            return None
        profile_code={'citizen':'CRL','organisational':'ORL','technical':'TRL'}.get(self.profile)
        if not profile_code:
            return None
        warnings=[]
        if diagnostics.get('material_conflict') is True:
            warnings.append('The model flagged a possible conflict in the evidence.')
        if diagnostics.get('evidence_incomplete') is True:
            warnings.append('The model flagged evidence as incomplete.')
        if diagnostics.get('consistency_check')!='consistent':
            warnings.append('The consistency check did not confirm the model explanation.')
        reason=('The model selected a registered anchor and cited active answers, but the score did not pass all '
                'evidence or adjacent-level checks. This is an unvalidated model suggestion, not a validated readiness result.')
        if warnings:
            reason+=' '+' '.join(warnings)
        return {'status':'unvalidated_model_suggestion','profile_code':profile_code,
                'level':anchor['level'],'anchor_id':anchor['id'],'anchor_label':anchor.get('label',''),
                'citations':[{'evidence_id':eid,'quote':active[eid]['text']} for eid in evidence_ids[:4]],
                'reason':reason,'validation_failure':validation_field}

    def _best_fit_model_estimate(self, score_client, scale, originals, scope_ready):
        """Ask the same scorer for a minimal, visibly unvalidated fallback.

        This is a recovery path only. It can never upgrade a result to a
        validated score and only accepts a registered anchor plus exact active
        respondent-answer references resolved by Python.
        """
        if not score_client or not scale or not originals or not hasattr(score_client,'estimate_profile'):
            return None
        payload={'profile':self.profile,'scope':self.context,'anchors':scale['anchors'],
                 'originals':originals}
        try:
            candidate=score_client.estimate_profile(payload)
        except (AssessmentError,httpx.HTTPError,ValueError) as exc:
            self._last_decision['score_estimate_failure']={
                'code':getattr(exc,'code','model_failure'),
                'field':getattr(exc,'field',None)}
            return None
        if not isinstance(candidate,dict):
            return None
        anchor=next((a for a in scale['anchors'] if a.get('id')==candidate.get('anchor_id')),None)
        active={row['id']:row for row in originals if row.get('id') and row.get('text')}
        citations=[];seen=set()
        for item in candidate.get('citations',[]):
            evidence_id=item.get('evidence_id') if isinstance(item,dict) else None
            if evidence_id not in active or evidence_id in seen:continue
            seen.add(evidence_id)
            citations.append({'evidence_id':evidence_id,'quote':active[evidence_id]['text']})
        if not anchor or not citations:
            return None
        profile_code={'citizen':'CRL','organisational':'ORL','technical':'TRL'}.get(self.profile)
        if not profile_code:return None
        reason=('Best-fit model estimate from the registered scale and cited answers. It has not passed the full evidence, scope, explanation and adjacent-level validation; a researcher should review it before relying on it.')
        if not scope_ready:
            reason+=' The assessed unit or remit was not fully established, so this estimate has an additional scope limitation.'
        return {'status':'unvalidated_model_suggestion','profile_code':profile_code,
                'level':anchor['level'],'anchor_id':anchor['id'],'anchor_label':anchor.get('label',''),
                'citations':citations[:4],'reason':reason,'validation_failure':'best_fit_recovery'}

    def _report(self, indicator_client=None, score_client=None, *, retry_unavailable=False, append_completion=True):
        self._report_core(indicator_client,score_client,retry_unavailable=retry_unavailable,
                          append_completion=append_completion)
        from .execution_trace import emit
        emit('assessment.profile.result',data={'result':self.suggestion,'scope':self.context})
        emit('assessment.indicator.result',data={'results':self.indicator_results})

    def _report_core(self, indicator_client=None, score_client=None, *, retry_unavailable=False, append_completion=True):
        self.assessment_started_at=datetime.now(timezone.utc).isoformat()
        prior_suggestion=deepcopy(self.suggestion)
        if self.interview_termination_reason is None:
            self.interview_termination_reason=self.stop_reason or 'natural_methodological_completion'
        self.stage = 'review'
        if append_completion:
            english='Thank you. We have finished the main questions.' if not self.partial else 'We stopped before exploring every part of the interview. This is a partial record.'
            greek='Ευχαριστώ. Ολοκληρώσαμε τις βασικές ερωτήσεις.' if not self.partial else 'Σταματήσαμε πριν εξερευνηθούν όλα τα σημεία. Πρόκειται για μερική καταγραφή.'
            self._assistant(self._localized(english,greek),act='completion_notice')
        if append_completion and self.fn.unresolved_gaps:
            self._assistant(self._localized('Some points were left uncertain or skipped. They remain explicit gaps; they do not automatically lower readiness.',
                'Ορισμένα σημεία παρέμειναν αβέβαια ή παραλείφθηκαν. Καταγράφονται ως κενά και δεν μειώνουν αυτόματα την ετοιμότητα.'),act='uncertainty')
        from .chat_score import validate_profile_match, PROFILE_SCORING_POLICY
        scale = self._rubric() if self.profile else None
        assessment_source_hashes=[]
        if self.architecture_v2 and scale:
            from .assessment_permissions import required_source_hashes
            assessment_source_hashes=required_source_hashes(self,'chat_profile_match')
        self.suggestion = {'status': 'abstained', 'level': None, 'anchor_id': None,
            'policy_version': POLICY, 'scoring_policy_version':PROFILE_SCORING_POLICY,
            'revision': self.revision, 'result_version':1, 'partial_interview':self.partial, 'rubric_version': (scale or {}).get('rubric_version'),
            'assessment_source_hashes':assessment_source_hashes,
            'explanation': 'There is not enough usable scoped evidence for an overall level.',
            'gaps': [], 'considered_evidence_ids': [], 'evidence_sufficiency': 'insufficient',
            'scoring_outcome':'not_run', 'external_verification': 'not_performed'}
        review_complete = True
        reviewed = []
        if self.architecture_v2:
            try:
                from .assessment_evidence import POLICY_VERSION as evidence_review_policy
                if ((self.assessment_evidence_review or {}).get('status') == 'completed'
                        and (self.assessment_evidence_review or {}).get('policy_version')==evidence_review_policy
                        and {r['evidence_id'] for r in self.assessment_evidence_review.get('messages',[])}.issubset({r['id'] for r in self.messages if r.get('role')=='respondent' and r.get('active')}) and not any(
                        row.get('evidence_status') == 'candidate_unreviewed'
                        for row in self.respondent_messages())):
                    reviewed = self.active_evidence()
                else:
                    if retry_unavailable:
                        self.assessment_evidence_review = None
                    from .assessment_evidence import review_transcript
                    reviewed = review_transcript(score_client, self)
            except Exception as exc:
                review_complete = False
                from .exception_diagnostics import report
                report(exc,stage='assessment.evidence_review',operation='ChatSession._report_core',
                       provider=getattr(score_client,'provider',None))
                self.assessment_evidence_review = {'status':'unavailable',
                    'profile':self.profile, 'source':'screened_original_transcript',
                    'revision':self.revision,
                    'failure_code':getattr(exc, 'code', 'assessment_evidence_review_unavailable'),
                    'failure_category':_assessment_failure_category(exc)}
                self.failures.append({'stage':'assessment_evidence_review',
                    'category':_assessment_failure_category(exc),
                    'code':getattr(exc, 'code', 'assessment_evidence_review_unavailable'),
                    'candidate_count':len(self.respondent_messages())})
        else:
            reviewed = self.active_evidence()
        mode_by_id = {row['evidence_id']:row.get('modes',[])
                      for row in (self.assessment_evidence_review or {}).get('messages', [])}
        origin_by_id = {row['evidence_id']:row.get('origins', ['uncertain_origin'])
                        for row in (self.assessment_evidence_review or {}).get('messages', [])}
        originals=[]
        for message in reviewed:
            row={'id':message['id'],'text':message['text'],
                 'information_exposure_ids':message.get('information_exposure_ids',[])}
            if self.architecture_v2:
                # Modes are non-exclusive cues. Never let a hypothetical clause
                # erase reported activity in the same respondent turn.
                row['evidence_modes']=mode_by_id.get(message['id'],[])
                row['evidence_origins']=origin_by_id.get(message['id'],['uncertain_origin'])
            else:
                row.update(objective=message.get('objective_id'),
                           evidence_mode=score_evidence_mode(message.get('objective_id')))
            originals.append(row)
        scope_ready = self.profile=='citizen' or (self.profile=='organisational' and self.context['organisation_or_unit'] and self.context['responsibilities']) or (self.profile=='technical' and self.context['technical_object'])
        scope_ready=scope_ready and self.context['scope_status']!='outside_remit'
        reuse_profile=bool(retry_unavailable and prior_suggestion
            and prior_suggestion.get('status')=='suggested'
            and prior_suggestion.get('revision')==self.revision
            and prior_suggestion.get('scoring_policy_version')==PROFILE_SCORING_POLICY
            and prior_suggestion.get('rubric_version')==(scale or {}).get('rubric_version')
            and prior_suggestion.get('assessment_source_hashes')==assessment_source_hashes)
        if not review_complete:
            failure=(self.assessment_evidence_review or {}).get('failure_category','assessment_failure')
            self.suggestion.update(status='unavailable',evidence_sufficiency='not_judged',scoring_outcome='assessment_unavailable_'+failure,
                explanation='The assessment could not be completed because transcript review was unavailable. Your recorded answers remain unchanged.',
                gaps=[failure.replace('_',' ')])
        elif not score_client:
            self.suggestion.update(status='unavailable',evidence_sufficiency='not_judged',scoring_outcome='assessment_unavailable_no_scorer',explanation='Automatic assessment was not available. This is not a finding about readiness.')
        elif not scope_ready:
            self.suggestion.update(status='abstained',scoring_outcome='scientific_abstention_scope',
                explanation='The assessed organisation or technical scope could not be established clearly enough to interpret readiness.',
                gaps=['The relevant unit, remit or technical object needs clarification.'])
        elif not originals:
            self.suggestion['scoring_outcome']='not_run_no_respondent_evidence'
        elif not self._call_limit_allows():
            self.suggestion.update(status='unavailable',evidence_sufficiency='not_judged',scoring_outcome='assessment_unavailable_operational_limit',explanation='The assessment could not run within the authorised processing limits. This is not a finding about readiness.')
        if reuse_profile:
            self.suggestion.update(prior_suggestion)
            self.suggestion['result_version']=int(prior_suggestion.get('result_version',1))+1
            self.suggestion['scoring_outcome']='validated_score_reused'
        if review_complete and score_client and scale and scope_ready and originals and self._call_limit_allows() and not reuse_profile:
            from .model_spec import thinking_enabled
            if not getattr(score_client, 'provider', None) and not thinking_enabled() and sum(len(m['text']) for m in originals) > 5000:
                self.suggestion['gaps'] = ['Complete original evidence exceeds this bounded judgment request. No evidence was silently omitted.']
            else:
                dialogue=[{'id':m['id'],'role':m['role'],'text':m['text'],'act':m.get('act'),
                           'active':m.get('active',True),'revision':m.get('revision'),
                           'in_reply_to':m.get('in_reply_to'),'supersedes':m.get('supersedes'),
                           'information_exposure_ids':m.get('information_exposure_ids',[])}
                          for m in self.messages if m.get('role') in {'respondent','assistant'}]
                payload = {'profile': self.profile, 'scope': self.context, 'anchors': scale['anchors'],
                           'participant_language':self.context.get('language','en'),
                           'guidance': scale['guidance'], 'originals': originals, 'supplied_information': self.exposures,
                           'dialogue':dialogue, 'exploration_gaps': self.fn.unresolved_gaps, 'partial_interview': self.partial}
                started = time.monotonic()
                try:
                    from .privacy import trusted_assessment_context
                    from .chat_score import evidence_aliases, exposure_aliases
                    aliases=(*evidence_aliases(payload),*exposure_aliases(payload),
                             *(f'turn-{index}' for index,_ in enumerate(payload.get('dialogue',[]),1)),
                             *(f'information-{index}' for index in range(1,len(payload.get('supplied_information',[]))+1)))
                    with trusted_assessment_context(self,aliases=aliases):
                        value = score_client.match_profile(payload)
                        value = validate_profile_match(value, payload)
                    self._last_decision['score_flag_diagnostics'] = deepcopy(
                        getattr(score_client, 'last_score_diagnostics', {}))
                    value['explanation']=participant_score_text(value.get('explanation'))
                    alternative=next((a for a in scale['anchors'] if a['id']==value['alternative_anchor_id']),None)
                    code={'citizen':'CRL','organisational':'ORL','technical':'TRL'}[self.profile]
                    raw_boundary=participant_score_text(value.get('boundary'))
                    value['boundary']=(f"Compared with {code} {alternative['level']} — {alternative['label']}: {raw_boundary}"
                                       if alternative and raw_boundary else raw_boundary)
                    anchor = next((a for a in scale['anchors'] if a['id']==value['selected_anchor_id']), None)
                    self.suggestion.update(status='suggested' if anchor else 'abstained',
                        level=anchor['level'] if anchor else None, anchor_id=anchor['id'] if anchor else None,
                        anchor=anchor, explanation=value['explanation'], boundary=value['boundary'],
                        assessment_source_hashes=assessment_source_hashes,
                        gaps=deepcopy(value.get('gaps',[])),
                        citations=value['citations'], alternative_anchor_id=value['alternative_anchor_id'],
                        material_conflict=value['material_conflict'], evidence_incomplete=value['evidence_incomplete'],
                        considered_evidence_ids=[m['id'] for m in originals],
                        evidence_sufficiency='provisionally_sufficient' if anchor else 'insufficient',
                        scoring_outcome='validated_score' if anchor else 'model_abstention_insufficient_evidence' if value['evidence_incomplete'] else 'model_abstention_material_conflict' if value['material_conflict'] else 'model_abstention')
                except (AssessmentError, httpx.HTTPError, ValueError) as exc:
                    code=getattr(exc,'code','model_failure')
                    field=getattr(exc,'field',None)
                    # The scorer may raise inside its validator before the
                    # successful-return assignment above. Preserve the
                    # original proposal flags/IDs for authenticated traces.
                    self._last_decision['score_flag_diagnostics']=deepcopy(
                        getattr(score_client,'last_score_diagnostics',{}))
                    model_estimate=self._unvalidated_model_estimate(
                        getattr(score_client,'last_score_diagnostics',{}),scale,originals,field)
                    participant_reason={
                        'explanation':'The scoring step did not provide a usable explanation tied to your answers, so no numeric result is shown.',
                        'boundary':'The scoring step did not provide a valid comparison with a neighboring level, so no numeric result is shown.',
                        'alternative_anchor_id':'The scoring step did not identify a valid neighboring level, so no numeric result is shown.',
                        'citations':'The scoring step did not provide verifiable quotations from your answers, so no numeric result is shown.'
                    }.get(field,'The scoring step did not produce a valid evidence-grounded result, so no numeric result is shown.')
                    self.suggestion.update(status='unavailable', explanation='A valid provisional profile judgment is unavailable. Your original words are retained.',
                                           gaps=[participant_reason],
                                           scoring_outcome='assessment_unavailable_'+('invalid_evidence' if code=='evidence' else 'rate_limited' if code=='service_busy' else _assessment_failure_category(exc)),
                                           evidence_sufficiency='not_judged', failure_code=code, validation_field=field,
                                           considered_evidence_ids=[m['id'] for m in originals])
                    if model_estimate:
                        self.suggestion['model_estimate']=model_estimate
                    diagnostics=getattr(score_client,'last_diagnostics',[])
                    last=diagnostics[-1] if diagnostics else {}
                    self.failures.append({'stage':'generic_profile_match','category':'model_schema' if code=='schema' else 'evidence_integrity' if code=='evidence' else 'model_transport',
                        'code':code,'attempts':sum(1 for d in diagnostics if d.get('stage')=='chat_profile_match' and 'attempt' in d),
                        'generation_calls':getattr(score_client,'last_metrics',{}).get('generation_calls'),
                        'transport_attempts':sum(1 for d in diagnostics if 'transport_attempt' in d),
                        'validation_field':field or last.get('validation_field'),
                        'completion_status':last.get('completion_status')})
                    validation_errors = [
                        item for item in diagnostics
                        if item.get('stage') == 'chat_profile_match' and item.get('validation_fields')
                    ]
                    if validation_errors:
                        self.failures[-1]['validation_errors'] = [
                            {'attempt': item.get('attempt'), 'fields': deepcopy(item['validation_fields'])}
                            for item in validation_errors
                        ]
                finally:
                    count=getattr(score_client,'last_metrics',{}).get('generation_calls')
                    elapsed=round(time.monotonic()-started,3)
                    self.calls+=count if count is not None else 1
                    self._last_decision['model_calls']=self._last_decision.get('model_calls',0)+(count if count is not None else 1)
                    self._last_decision['latency_seconds']=round(self._last_decision.get('latency_seconds',0)+elapsed,3)
                    self.metrics.append({'generation_calls':count,'wall_seconds':elapsed,'stage':'generic_profile_match',
                                         'prompt_tokens':getattr(score_client,'last_metrics',{}).get('prompt_tokens'),
                                         'generated_tokens':getattr(score_client,'last_metrics',{}).get('generated_tokens'),
                                         'reasoning_characters':getattr(score_client,'last_metrics',{}).get('reasoning_characters',0),
                                         'reasoning_enabled':getattr(score_client,'last_settings',{}).get('enable_thinking',False),
                                         'generation_http_seconds':getattr(score_client,'last_metrics',{}).get('generation_http_seconds'),
                                         'model_wait_seconds':getattr(score_client,'last_metrics',{}).get('model_wait_seconds'),
                                         'considered_evidence_ids':[m['id'] for m in originals]})
        # If full scoring abstained, failed validation, or could not run because
        # scope was incomplete, offer a separately labelled best-fit estimate
        # when active respondent evidence exists. This bounded recovery never
        # replaces a validated result and never invents a default level.
        if (not self.architecture_v2 and not self._has_model_score() and not (self.suggestion or {}).get('model_estimate')
                and score_client and scale and originals and self._call_limit_allows(1)):
            estimate_started=time.monotonic()
            estimate=self._best_fit_model_estimate(score_client,scale,originals,scope_ready)
            estimate_metrics=getattr(score_client,'last_metrics',{})
            estimate_calls=estimate_metrics.get('generation_calls',0)
            self.calls+=estimate_calls
            self._last_decision['model_calls']=self._last_decision.get('model_calls',0)+estimate_calls
            elapsed=round(time.monotonic()-estimate_started,3)
            self.metrics.append({'generation_calls':estimate_calls,'wall_seconds':elapsed,
                'stage':'profile_best_fit_recovery','generated_tokens':estimate_metrics.get('generated_tokens'),
                'reasoning_enabled':getattr(score_client,'last_settings',{}).get('enable_thinking',False),
                'considered_evidence_ids':[row['id'] for row in originals]})
            if estimate:
                self.suggestion['model_estimate']=estimate
                self.suggestion['scoring_outcome']='unvalidated_best_fit_estimate'
                self._last_decision['score_estimate_diagnostics']=deepcopy(
                    getattr(score_client,'last_estimate_diagnostics',{}))
        self._project_concerns()
        if self.architecture_v2:
            from .fn_indicator_report import run_indicator_report
            run_indicator_report(self, indicator_client)
        else:
            self._indicator_report(indicator_client)
        considered_ids = [m['id'] for m in originals]
        citation_ids = list(dict.fromkeys(c['evidence_id'] for c in self.suggestion.get('citations', [])))
        self._last_decision['assessment'] = {
            'profile': self.profile,
            'scope': {key:{'present':bool(self.context.get(key)),'status':self.context.get('scope_status')}
                for key in ('organisation_or_unit','responsibilities','technical_object','object_version','intended_environment')},
            'scale_source':deepcopy((scale or {}).get('source')),
            'scale_version':(scale or {}).get('rubric_version'),
            'candidate_anchor_ids':[a['id'] for a in (scale or {}).get('anchors',[])],
            'candidate_scope':'all nine anchors were supplied to the bounded comparison request; model reasoning is not independently observable',
            'selected_anchor_id':self.suggestion.get('anchor_id'),
            'closest_alternative_anchor_id':self.suggestion.get('alternative_anchor_id'),
            'unvalidated_model_suggestion_anchor_id':(self.suggestion.get('model_estimate') or {}).get('anchor_id'),
            'unvalidated_model_suggestion_evidence_ids':[
                row['evidence_id'] for row in (self.suggestion.get('model_estimate') or {}).get('citations',[])],
            'supporting_evidence_ids':citation_ids,
            'contradictory_evidence_ids':None,
            'contradiction_note':'The score response reports a conflict flag, not message-level contradiction attribution.',
            'material_conflict_flag':self.suggestion.get('material_conflict',False),
            'evidence_incomplete_flag':self.suggestion.get('evidence_incomplete',True),
            'missing_evidence':deepcopy(self.suggestion.get('gaps',[])),
            'considered_evidence_ids':considered_ids,'omitted_evidence_ids':[],
            'status':self.suggestion.get('status'),
            'validation':'exact_quote_and_active_evidence_checked' if self.suggestion.get('status')=='suggested' else 'abstained_or_unavailable',
            'uncertainty':self.suggestion.get('evidence_sufficiency')}
        self._review_prompt()
        self.assessment_completed_at=datetime.now(timezone.utc).isoformat()

    def _review_prompt(self):
        if self.architecture_v2:
            result = self.suggestion or {}
            if self._has_model_score():
                anchor = result['anchor']
                code = {'citizen': 'CRL', 'organisational': 'ORL', 'technical': 'TRL'}[self.profile]
                text = (f"Η προσωρινή σας αξιολόγηση ετοιμότητας είναι {result['level']} — {anchor['label']}."
                        if self.context.get('language')=='el' else f"Your provisional readiness level is {result['level']} — {anchor['label']}.")
                text += '\n\n' + result['explanation']
                if result.get('boundary'):
                    text += '\n\n' + result['boundary']
                gaps=[str(item).strip() for item in result.get('gaps',[]) if str(item).strip()]
                if gaps:text += '\n\nPoints that remain unclear: ' + '; '.join(gaps[:3])
                text += ('\n\nΣυμφωνείτε με αυτό το επίπεδο ετοιμότητας; Αν διαφωνείτε, πείτε μου ποιο επίπεδο περιγράφει καλύτερα την κατάστασή σας και γιατί. Μπορείτε επίσης να κάνετε μια ερώτηση ή να πείτε ότι δεν είστε σίγουροι.'
                    if self.context.get('language')=='el' else '\n\nDo you agree with this readiness level? If you disagree, tell me which level better reflects your situation and why. You can also ask a question or say you are unsure.')
                self.review_step='self_assessment'
            else:
                outcome=result.get('scoring_outcome','')
                if result.get('status')=='abstained':
                    text=result.get('explanation') or self._localized('The conversation did not establish enough relevant evidence for a defensible provisional level.',
                        'Η συζήτηση δεν τεκμηρίωσε επαρκή σχετικά στοιχεία για ένα αξιόπιστο προσωρινό επίπεδο.')
                    gaps=[str(item).strip() for item in result.get('gaps',[]) if str(item).strip()]
                    if gaps:
                        text += (' Τα στοιχεία που παραμένουν ασαφή είναι: ' if self.context.get('language')=='el' else ' The evidence that remains unclear is: ') + '; '.join(gaps[:2]) + '.'
                    text += (' Θα θέλατε να συνεχίσουμε λίγο ακόμη συζητώντας αυτό το σημείο; Μπορείτε επίσης να δηλώσετε αβεβαιότητα ή να ολοκληρώσετε εδώ. Δεν υπάρχει αριθμητικό αποτέλεσμα για επαλήθευση.'
                        if self.context.get('language')=='el' else ' Would you be comfortable continuing with a little more discussion of that point? You may also remain unsure or finish here. There is no numeric result to validate.')
                    self.review_step='insufficient_continuation'
                elif outcome.startswith('assessment_unavailable_source_permission'):
                    text=self._localized('I could not complete the assessment because this transcript or scoring source is not authorised for processing. This is not a finding about your readiness.',
                        'Δεν μπόρεσα να ολοκληρώσω την αξιολόγηση επειδή δεν επιτρέπεται η επεξεργασία αυτής της συνομιλίας ή της πηγής αξιολόγησης. Αυτό δεν αποτελεί κρίση για την ετοιμότητά σας.')
                    self.review_step='non_numeric_result'
                elif outcome.startswith('assessment_unavailable_'):
                    text=self._localized('The assessment step could not be completed because of a processing problem. This is not a finding about your readiness.',
                        'Η αξιολόγηση δεν ολοκληρώθηκε λόγω τεχνικού προβλήματος. Αυτό δεν αποτελεί κρίση για την ετοιμότητά σας.')
                    self.review_step='non_numeric_result'
                else:
                    text=result.get('explanation') or self._localized('The conversation did not establish enough relevant evidence for a defensible provisional level.',
                        'Η συζήτηση δεν τεκμηρίωσε επαρκή σχετικά στοιχεία για ένα αξιόπιστο προσωρινό επίπεδο.')
                    text += (' Μπορείτε να δείτε την κλίμακα, να μοιραστείτε χωριστά τη δική σας εκτίμηση, να δηλώσετε αβεβαιότητα ή να ολοκληρώσετε εδώ.'
                        if self.context.get('language')=='el' else ' You can review the scale, share your own view separately, remain unsure, or finish here.')
                    self.review_step='self_assessment'
            self._assistant(text, act='result_review')
            return
        if not self._has_model_score():
            estimate=(self.suggestion or {}).get('model_estimate')
            if estimate:
                text=(f"Unvalidated model estimate: {estimate['profile_code']} {estimate['level']} — {estimate['anchor_label']}. "
                    "This estimate did not pass the full evidence and boundary checks; it is not a validated readiness result. "
                    "Please read the registered scale below and choose the level that best describes your situation, or say you are unsure.")
                self._assistant(text,act='assessment_gap')
                self.review_step='self_assessment'
                self._assistant('Your self-assessment',act='self_assessment_scale')
                return
            reason=(self.suggestion or {}).get('explanation') or ''
            gaps=(self.suggestion or {}).get('gaps') or []
            if reason.startswith('A valid provisional profile judgment is unavailable'):
                reason=''
            detail=' '.join([reason, *[str(g) for g in gaps if g]])
            detail=re.sub(r'\s+',' ',detail).strip()
            if not detail:
                detail='The evidence did not support a validated provisional result.'
            self._assistant(detail+' You may comment, say you are unsure, or finish without a score. No level is invented.',act='assessment_gap')
            return
        config=specification()['review'][flow_key(self.profile,self.depth)]
        text=config['question'].format(level=self.suggestion['level'])
        anchor=(self.suggestion or {}).get('anchor') or {}
        label=anchor.get('label')
        if label:
            code={'citizen':'CRL','organisational':'ORL','technical':'TRL'}[self.profile]
            text=f"Provisional result: {code} {self.suggestion['level']} — {label}.\n\n{self.suggestion.get('explanation','')}"
            boundary=self.suggestion.get('boundary')
            if boundary:text+='\n\nBoundary: '+boundary
            gaps=self.suggestion.get('gaps') or []
            if gaps:text+='\n\nRemaining uncertainty: '+'; '.join(gaps)
            text+='\n\nYou may view the registered scale, then tell me naturally whether this level fits your situation. If you disagree, you can explain which level fits better and why.'
        else:
            text+='\n\nYou may view the registered scale and choose the level that best describes your current situation.'
        self._assistant(text,act='result_review')
        if self._has_numeric_result():
            self.review_step='self_assessment'
            self._assistant('Your self-assessment',act='self_assessment_scale')

    def _clarify_result_question(self, text, score_client=None):
        """Answer a result question without changing its score or review state."""
        question=self._user(text,False,'assessment_clarification_request')
        result=self.suggestion or {}
        reply=None
        citations=result.get('citations',[])
        originals={row['id']:row for row in self.messages
                   if row.get('role')=='respondent' and row.get('active') is not False
                   and row.get('evidence_status')=='respondent_provided'}
        straightforward=bool(re.search(r'\blevel\b|\bwhich answers\b|\bwhat did i say\b|\bunderstand\w*\b|\bbenefits?\b|\brisks?\b',text,re.I))
        if (not straightforward and result.get('status')=='suggested' and citations and score_client is not None
                and hasattr(score_client,'clarify_profile_result')
                and (getattr(getattr(score_client,'provider',None),'name',None) not in {'openai','anthropic'}
                     or (hasattr(score_client,'remote_permission_for')
                         and score_client.remote_permission_for('chat_result_clarification')))):
            try:
                from .chat_score import PROFILE_SCORING_POLICY
                aliases={}
                cited=[]
                for index,citation in enumerate(citations[:4],1):
                    evidence_id=citation.get('evidence_id') if isinstance(citation,dict) else None
                    original=originals.get(evidence_id)
                    if original is None:continue
                    alias=f'evidence-{index}'
                    aliases[alias]=evidence_id
                    prompt=next((row for row in self.messages if row.get('id')==original.get('in_reply_to')
                                 and row.get('role')=='assistant'),None)
                    cited.append({'evidence_reference':alias,
                        'interviewer_question':prompt.get('text') if prompt else '',
                        'respondent_answer':original['text'],
                        'evidence_origins':next((row.get('origins', ['uncertain_origin']) for row in
                            (self.assessment_evidence_review or {}).get('messages',[])
                            if row.get('evidence_id')==evidence_id),['uncertain_origin'])})
                if cited:
                    # A participant may ask about relevant testimony that was
                    # not among the scorer's selected citations. Supply the
                    # screened original answers and their linked questions so
                    # the clarification can acknowledge that testimony without
                    # silently treating it as part of the existing judgment.
                    transcript=[]
                    for original in originals.values():
                        prompt=next((row for row in self.messages if row.get('id')==original.get('in_reply_to')
                                     and row.get('role')=='assistant'),None)
                        if prompt:
                            transcript.append({'id':prompt['id'],'role':'interviewer','text':prompt['text']})
                        transcript.append({'id':original['id'],'role':'respondent','text':original['text'],
                            'in_reply_to':prompt['id'] if prompt else None,
                            'evidence_origins':next((row.get('origins',['uncertain_origin']) for row in
                                (self.assessment_evidence_review or {}).get('messages',[])
                                if row.get('evidence_id')==original['id']),['uncertain_origin'])})
                    anchor=result.get('anchor') or {}
                    scale=[{'level':row['level'],'label':row.get('label',''),
                            'description':row.get('description','')} for row in self._rubric()['anchors']]
                    payload={'profile':self.profile,'participant_language':self.context.get('language','en'),'question':text,
                        'selected_result':{'level':result.get('level'),'label':anchor.get('label',''),
                            'explanation':result.get('explanation',''),'boundary':result.get('boundary',''),
                            'gaps':result.get('gaps',[])},
                        'registered_scale':scale,'cited_dialogue':cited,'transcript':transcript,
                        'assessment_policy':PROFILE_SCORING_POLICY}
                    from .privacy import trusted_assessment_context
                    started=time.monotonic()
                    try:
                        with trusted_assessment_context(self,aliases=tuple(aliases)):
                            reply=score_client.clarify_profile_result(payload)
                    finally:
                        metrics=getattr(score_client,'last_metrics',{})
                        calls=max(0,metrics.get('generation_calls',0))
                        self.calls+=calls
                        self.metrics.append({'stage':'chat_result_clarification','generation_calls':calls,
                            'wall_seconds':round(time.monotonic()-started,4),
                            **{key:metrics[key] for key in ('prompt_tokens','generated_tokens',
                                'generation_http_seconds') if key in metrics}})
            except Exception as exc:
                from .exception_diagnostics import category
                self.failures.append({'stage':'chat_result_clarification','category':category(exc),
                    'code':getattr(exc,'code','clarification_unavailable'),'revision':self.revision})
        if not reply:
            explanation=str(result.get('explanation') or '').strip()
            gaps=[str(item).strip() for item in result.get('gaps',[]) if str(item).strip()]
            if result.get('status')=='suggested' and explanation:
                reply='The provisional result was based on what you described: '+explanation
                if result.get('boundary'):reply+=' '+result['boundary']
                quoted=[]
                for citation in citations:
                    original=originals.get(citation.get('evidence_id'))
                    quote=citation.get('quote')
                    if original and isinstance(quote,str) and quote in original['text']:quoted.append(quote)
                if quoted:reply+=' The stored supporting answers were: '+'; '.join('“'+quote+'”' for quote in quoted[:4])+'.'
                reply+=' This is a provisional best fit, not proof that every lower-level capability was demonstrated. Proposed or hypothetical activity is not evidence that it actually happened.'
                if gaps:reply+=' The conversation did not establish: '+'; '.join(gaps[:2])+'.'
                if reply[-1] not in '.!?':reply+='.'
            else:
                reply='I cannot provide a further assessment explanation right now. The result remains unchanged, and you can still review the scale or choose your own level.'
        self._assistant(reply,act='assessment_clarification')
        self._last_decision.update(accepted_action='assessment_clarification',
            clarification_of_result=True,assessment_changed=False,
            clarification_request_id=question['id'])

    def _fn_review(self, text, score_client=None, client=None):
        value=text.strip().casefold().rstrip('.!')
        empty=value in {'no changes','nothing to add','no additional facts','nothing','no'}
        review_intent=participant_review_intent(text)
        if self.profile and review_intent['kind'] in {'scale','definition'}:
            self._user(text,False,'scale_request')
            level=[None,str(review_intent['level'])] if review_intent['kind']=='definition' else None
            anchors=self._rubric()['anchors']
            selected=[a for a in anchors if level and a['level']==int(level[1])] if level else anchors
            if level:
                self._assistant('\n\n'.join(f"{a['level']} · {a['label']}\n{a['description']}" for a in selected),act='assessment_scale_answer')
            else:
                self._assistant('Here is the registered readiness scale. You can choose your own level or remain unsure. This is separate from any automatic result.',act='scale_disclosure')
                self.messages[-1]['scale']=self._rubric()
            return
        if self.profile and re.search(r'\b(?:why|reason|how come)\b',value) and re.search(r'\b(?:no score|unavailable|no result|not produced|fail|failed)\b',value):
            self._user(text,False,'assessment_status_request')
            result=self.suggestion or {}
            status=result.get('status')
            suffix=' You may review the registered scale, but no numeric self-assessment can be recorded without a valid result.' if status=='unavailable' else ' You may review the registered scale and share an independent view if you wish.'
            self._assistant(('Processing did not produce a valid assessment. This is not a finding of low readiness. Your answers remain recorded; an authorised operator can retry only the assessment.' if status=='unavailable' else result.get('explanation','No automatic assessment is available.'))+suffix,act='assessment_status')
            return
        if _assessment_question(text) and self.review_step in {
                None,'self_assessment','self_assessment_reason','result_reason','explanation',
                'estimate_reason','detail','outstanding'}:
            self._clarify_result_question(text,score_client)
            return
        if self.architecture_v2 and self.stage=='review':
            if self.review_step=='non_numeric_result':
                stop=direct_intent(text)=='stop'
                numeric=review_intent.get('kind')=='selected' or bool(re.search(r'\b(?:level\s*|CRL\s*|ORL\s*|TRL\s*)([1-9])\b|^\s*[1-9]\s*[.! ]*$',text,re.I))
                if numeric:
                    self._user(text,False,'self_assessment_unavailable')
                    self._assistant(self._localized('There is no validated numeric result to review. Your number cannot be recorded as a readiness assessment. You may leave a comment or finish this review.',
                        'Δεν υπάρχει επικυρωμένο αριθμητικό αποτέλεσμα για έλεγχο. Ο αριθμός σας δεν μπορεί να καταγραφεί ως αξιολόγηση ετοιμότητας. Μπορείτε να αφήσετε σχόλιο ή να ολοκληρώσετε τον έλεγχο.'),act='assessment_gap')
                    return
                row=self._user(text,False,'review_completion' if empty or stop else 'result_review')
                status='completed_without_numeric_result' if empty or stop else 'comment_recorded_without_numeric_result'
                self.participant_review={'text':row['text'],'response_id':row['id'],'choice':'finish_without_numeric_result' if status.startswith('completed') else 'comment',
                    'validation':'not_validatable_without_numeric_result','status':status,
                    'model_result_revision':(self.suggestion or {}).get('revision'),'independent_validation':False,
                    'readiness_evidence':False,'automatic_reassessment':False}
                self.stage='ended';self.participant_review_completed=True
                self._assistant(self._localized('Thank you. Your review is recorded. No numeric readiness result was available, and no numerical self-assessment was recorded.',
                    'Ευχαριστώ. Ο έλεγχός σας καταγράφηκε. Δεν υπήρχε αριθμητικό αποτέλεσμα ετοιμότητας και δεν καταγράφηκε αριθμητική αυτοαξιολόγηση.'),act='end')
                return
            if self.review_step=='insufficient_continuation':
                affirmative=bool(re.fullmatch(r"(?:yes(?:[, ]+please)?|yes[, ]+i can continue|i can continue|let's continue|let us continue|continue|okay|ok|sure|that is fine|i am happy to continue)[.! ]*",value))
                if affirmative:
                    from .natural_turn import run_turn
                    if not self.initial_results:
                        self.initial_results.append({'suggestion':deepcopy(self.suggestion),'indicator_results':deepcopy(self.indicator_results),
                            'reason':'scientific_abstention_before_voluntary_continuation','revision':(self.suggestion or {}).get('revision')})
                    self.stage='conversation';self.review_step=None
                    self.partial=False;self.stop_reason=None
                    return run_turn(self,text,client,administrative=True)
                if re.fullmatch(r"(?:no|no thanks|not now|i cannot|i can't|finish|stop|no changes)[.! ]*",value):
                    self._user(text,False,'continuation_declined')
                    self.participant_review={'status':'declined','choice':'continuation_declined','validation':'not_applicable',
                        'independent_validation':False,'readiness_evidence':False}
                    self.stage='ended';self.participant_review_completed=True
                    self._assistant('Understood. The assessment remains an abstention because the relevant evidence was not established. We can finish here.',act='end')
                    return
            intent=participant_review_intent(text)
            if intent['kind']=='agreed' and self._has_model_score():
                row=self._user(text,False,'participant_review_agreement')
                self.participant_review={'text':row['text'],'response_id':row['id'],'choice':'agreed_with_ai_result',
                    'validation':'participant_agreed_with_ai_provisional','status':'agreed',
                    'preferred_level':self.suggestion.get('level'),'model_result_revision':self.suggestion.get('revision'),
                    'independent_validation':False,'readiness_evidence':False,'automatic_reassessment':False}
                self.stage='ended';self.participant_review_completed=True
                self._assistant(self._localized('Thank you. I recorded that you agree with the provisional result. This is your review of the AI suggestion, not an independent scientific validation.',
                    'Ευχαριστώ. Κατέγραψα ότι συμφωνείτε με το προσωρινό αποτέλεσμα. Πρόκειται για τη δική σας αξιολόγηση της πρότασης της ΤΝ και όχι για ανεξάρτητη επιστημονική επικύρωση.'),act='end')
                return
            if intent['kind']=='rejected' and self._has_model_score():
                row=self._user(text,False,'participant_review_disagreement')
                levels=intent.get('levels') or []
                selected=levels[-1] if levels else None
                why=intent.get('reason')
                if not why:
                    match_why=re.search(r'\b(?:because|as)\s+(.+)',text,re.I)
                    why=match_why[1].strip() if match_why else None
                self.participant_review={'text':row['text'],'response_id':row['id'],'choice':'disagreed',
                    'validation':'participant_disagreed_with_ai_provisional','status':'disagreed' if selected and why else 'awaiting_disagreement_detail',
                    'preferred_level':selected,'reason_text':why,
                    'reason_response_id':row['id'] if why else None,'reason_is_readiness_evidence':False,
                    'model_result_revision':self.suggestion.get('revision'),'independent_validation':False,
                    'readiness_evidence':False,'automatic_reassessment':False}
                if selected and why:
                    self.stage='ended';self.participant_review_completed=True
                    self._assistant(self._localized('Thank you. I recorded your disagreement, preferred level and explanation separately. The AI provisional result is unchanged.',
                        'Ευχαριστώ. Κατέγραψα χωριστά τη διαφωνία σας, το επίπεδο που προτιμάτε και την εξήγησή σας. Το προσωρινό αποτέλεσμα της ΤΝ παραμένει αμετάβλητο.'),act='end')
                else:
                    self.stage='review_addition';self.review_step='disagreement_detail'
                    missing='which level better reflects your situation' if not selected else 'what makes that level fit better'
                    prompt=(f'Κατέγραψα τη διαφωνία σας· το προσωρινό αποτέλεσμα παραμένει αμετάβλητο. Παρακαλώ πείτε μου {"ποιο επίπεδο περιγράφει καλύτερα την κατάστασή σας" if not selected else "τι κάνει αυτό το επίπεδο καταλληλότερο"}.'
                        if self.context.get('language')=='el' else f'I recorded that you disagree; the provisional result is unchanged. Please tell me {missing}.')
                    self._assistant(prompt,act='review_addition')
                return
            if intent['kind']=='uncertain':
                row=self._user(text,False,'participant_review_uncertainty')
                self.participant_review={'text':row['text'],'response_id':row['id'],'choice':'uncertain','validation':'uncertain',
                    'status':'uncertain','model_result_revision':(self.suggestion or {}).get('revision'),
                    'independent_validation':False,'readiness_evidence':False}
                self.stage='ended';self.participant_review_completed=True
                self._assistant(self._localized('Thank you. I recorded that you are unsure. The provisional result remains unchanged.',
                    'Ευχαριστώ. Κατέγραψα ότι δεν είστε σίγουροι. Το προσωρινό αποτέλεσμα παραμένει αμετάβλητο.'),act='end')
                return
            if self.review_step in {'self_assessment','insufficient_continuation'} and not self._has_model_score():
                match=re.search(r'\b(?:level\s*|επίπεδο\s*)?([1-9])\b',value)
                if match or intent['kind']=='uncertain':
                    row=self._user(text,False,'participant_self_assessment')
                    why=re.search(r'\b(?:because|as|γιατί|επειδή|καθώς)\s+(.+)',text,re.I)
                    self.participant_review={'text':row['text'],'response_id':row['id'],'choice':'participant_self_assessment',
                        'validation':'participant_only_self_assessment','status':'uncertain' if intent['kind']=='uncertain' else 'recorded',
                        'preferred_level':int(match[1]) if match else None,'reason_text':why[1].strip() if why else None,
                        'reason_is_readiness_evidence':False,'model_result_revision':(self.suggestion or {}).get('revision'),
                        'independent_validation':False,'readiness_evidence':False}
                    self.stage='ended';self.participant_review_completed=True
                    self._assistant('Thank you. I recorded your view separately. There is no automatic numeric readiness result, and your self-assessment does not replace one.',act='end')
                    return
        if self.architecture_v2 and self.stage=='review_addition' and self.review_step=='disagreement_detail':
            row=self._user(text,False,'participant_review_disagreement_detail')
            self.participant_review['text']+='\n'+row['text']
            self.participant_review['detail_response_id']=row['id']
            level=re.search(r'\b(?:level\s*)?([1-9])\b',value)
            why=re.search(r'\b(?:because|as)\s+(.+)',text,re.I)
            if level:self.participant_review['preferred_level']=int(level[1])
            if why:self.participant_review['reason_text']=why[1].strip()
            self.participant_review['status']='disagreed' if self.participant_review.get('preferred_level') and self.participant_review.get('reason_text') else 'awaiting_disagreement_detail'
            if self.participant_review['status']=='disagreed':
                self.stage='ended';self.participant_review_completed=True
                self._assistant('Thank you. I recorded your disagreement, preferred level and explanation separately. The AI provisional result is unchanged.',act='end')
            else:self._assistant('I still need your alternative level and/or the reason for your view. You may also finish without adding more.',act='review_addition')
            return
        if self.stage=='review_addition':
            if self.review_step in {'estimate_reason','result_reason','self_assessment_reason'}:
                no_reason=empty or bool(re.fullmatch(r'(?:i already chose|i have already chosen|already answered|nothing else to add)[.! ]*',value))
                if self.review_step=='self_assessment_reason' and no_reason:
                    self._user(text,False,'review_completion')
                    self.stage='ended';self.participant_review_completed=True
                    self._assistant('Thank you. Your self-assessment is recorded separately from the interview evidence. No reason was added, and the automatic result remains unchanged.',act='end')
                    return
                row=self._user(text,False,'result_review_reason')
                self.participant_review['reason_text']=row['text']
                self.participant_review['reason_response_id']=row['id']
                self.participant_review['reason_is_readiness_evidence']=False
                if self.review_step=='estimate_reason':
                    self.participant_review['status']='respondent_review_recorded_pending_human_review'
                elif self.review_step=='self_assessment_reason' and self.participant_review.get('model_estimate'):
                    preferred=self.participant_review.get('preferred_level')
                    estimate_level=(self.suggestion or {}).get('model_estimate',{}).get('level')
                    if preferred is not None and estimate_level is not None:
                        same=preferred==estimate_level
                        self.participant_review['choice']='same_as_unvalidated_estimate' if same else 'different_from_unvalidated_estimate'
                        self.participant_review['validation']='respondent_agrees_with_estimate' if same else 'respondent_disagrees_with_estimate'
                    self.participant_review['status']='pending_human_review'
                self.stage='ended';self.participant_review_completed=True
                self._assistant('Thank you. Your self-assessment and reason are recorded separately from the interview evidence. Any automatic assessment remains unchanged; download a copy to keep your record.',act='end')
                return
            if empty:
                self._user(text,False,'review_completion')
                self.stage='ended';self.participant_review_completed=True
                self._assistant('Thank you. Your comments are recorded with review pending. The initial model suggestion is unchanged. Contact follow-up is unavailable; download a copy to keep your record.',act='end')
                return
            row=self._user(text,True,'additional_evidence')
            self.participant_review.setdefault('additional_evidence_ids',[]).append(row['id'])
            if self.architecture_v2:
                self.participant_review['status'] = 'pending_after_new_evidence'
            if not self.initial_results:
                self.initial_results.append({'suggestion':deepcopy(self.suggestion),'indicator_results':deepcopy(self.indicator_results),
                    'reason':'Additional evidence after result; no automatic reassessment','revision':(self.suggestion or {}).get('revision')})
            config=specification()['review'][flow_key(self.profile,self.depth)]
            if self.review_step=='explanation' and self.participant_review.get('choice') in {'B','C','D'}:
                self.review_step='detail'
                self._assistant(config['detail'],act='review_addition')
                return
            if self.profile=='technical' and self.review_step=='detail':
                self.review_step='outstanding'
                self._assistant(config['outstanding'],act='review_addition')
                return
            self.stage='ended';self.participant_review_completed=True
            self._assistant('Thank you. I recorded the additional information for review. The initial provisional result has not changed. No contact follow-up service is available; download a copy to keep it.',act='end')
            return
        if self.stage=='review' and self.review_step=='self_assessment':
            is_unsure=value in {'unsure','not sure','e','i am not sure','i’m not sure'}
            if empty:
                self._user(text,False,'review_completion'); self.stage='ended'; self.participant_review_completed=True
                self._assistant('Thank you. Your original answers and any assessment outcome are retained without a participant-selected level.',act='end'); return
            if review_intent['kind']=='rejected':
                row=self._user(text,False,'participant_review_disagreement')
                self.participant_review={'text':row['text'],'response_id':row['id'],'choice':'disagrees',
                    'preferred_level':None,'rejected_levels':review_intent.get('levels',[]),
                    'status':'pending_human_review','independent_validation':False,'automatic_reassessment':False}
                self._assistant('I have recorded your disagreement; the automatic result is unchanged. Which level, if any, feels closer? You can also remain unsure or finish without choosing.',act='self_assessment_scale')
                return
            is_unsure=is_unsure or review_intent['kind']=='uncertain'
            match=re.match(r'([1-9])',str(review_intent['level'])) if review_intent['kind']=='selected' else None
            if not match and not is_unsure:
                self._user(text,False,'self_assessment_invalid_choice')
                self._assistant('Please choose one of the nine levels shown above, or choose “I am not sure”.',act='self_assessment_scale')
                return
            preferred=int(match[1]) if match else None
            row=self._user(text,False,'participant_self_assessment')
            estimate_only=(not self._has_model_score() and bool((self.suggestion or {}).get('model_estimate')))
            same=preferred==self.suggestion.get('level') if preferred is not None and self._has_model_score() and not estimate_only else None
            self.participant_review={'text':row['text'],'response_id':row['id'],
                'choice':('same_level' if same is True else 'different_level' if same is False else
                    'same_as_unvalidated_estimate' if estimate_only and preferred==self.suggestion['model_estimate'].get('level') else
                    'different_from_unvalidated_estimate' if estimate_only and preferred is not None else 'independent_level' if preferred is not None else 'uncertain'),
                'validation':'respondent_self_assessment_recorded','status':'pending_human_review',
                'preferred_level':preferred,'self_assessment_anchor_id':next((a['id'] for a in self._rubric()['anchors'] if a['level']==preferred),None) if preferred is not None else None,
                'self_assessment_is_readiness_evidence':False,'independent_validation':False,
                'model_result_revision':(self.suggestion or {}).get('revision'),'automatic_reassessment':False}
            self.participant_review['selection_confidence']=review_intent.get('confidence','stated')
            if estimate_only:
                self.participant_review.update(model_estimate=True,validation='unvalidated_estimate_participant_opinion')
            if review_intent['kind']=='uncertain':self.participant_review['candidate_levels']=review_intent.get('levels',[])
            reason=re.search(r'\b(?:because|γιατί|επειδή|καθώς)\s+(.+)',text,re.I)
            if reason:
                self.participant_review.update(reason_text=reason[1],reason_response_id=row['id'],reason_is_readiness_evidence=False)
                self.stage='ended';self.participant_review_completed=True
                self._assistant('Thank you. Your independent self-assessment and reason are recorded separately. The automatic result remains unchanged.',act='end')
                return
            self.stage='review_addition';self.review_step='self_assessment_reason'
            prompt=('What makes this level feel right for you? You can also finish without giving a reason.' if preferred is not None else
                    'What leaves you unsure about which level best describes your situation? You can also finish without adding a reason.')
            self._assistant(prompt,act='review_addition')
            return
        # Literal A–E and their conversational meanings are interaction choices,
        # never readiness evidence. A number is a separate participant preference.
        match=re.fullmatch(r'([a-e])(?:[. :]\s*(.*))?',value)
        if match and match[2] and (re.search(r'\b(?:or|maybe)\s+[a-e]\b',match[2]) or
                (match[1]=='a' and re.search(r'\b(?:but|however|missing|disagree|not)\b',match[2]))):
            self._user(text,False,'review_clarification')
            self._assistant('Which choice best fits your view: A, B, C, D or E? You can also explain what leaves you uncertain.',act='review_clarification')
            return
        choice=match[1].upper() if match else None
        preferred=re.search(r'\b(?:prefer|level|CRL|ORL|TRL|choose)\s*(?:level\s*)?([1-9])\b',text,re.I) or re.fullmatch(r'\s*([1-9])[.! ]*',text)
        if not choice:
            if re.search(r'\b(?:higher|too low)\b',value):choice='C'
            elif re.search(r'\b(?:lower|too high)\b',value):choice='D'
            elif re.search(r'\b(?:missing|mostly|disagree)\b',value):choice='B'
            elif re.search(r'\b(?:not sure|unsure|uncertain)\b',value):choice='E'
            elif empty or re.search(r'^(?:i agree|agrees?|it describes (?:me|the organisation|the system) well|that fits|looks right)',value):choice='A'
            elif preferred and self._has_model_score():choice='C' if int(preferred[1])>self.suggestion['level'] else 'D' if int(preferred[1])<self.suggestion['level'] else 'A'
        if preferred and not self._has_numeric_result():
            self._user(text,False,'self_assessment_unavailable')
            self._assistant('There is no valid numeric model result to validate. You can leave a comment or finish without a score.',act='assessment_gap')
            return
        row=self._user(text,False,'result_review')
        estimate_only=(not self.architecture_v2 and bool((self.suggestion or {}).get('model_estimate'))
                       and not self._has_model_score())
        self.participant_review={'text':text,'response_id':row['id'],'choice':choice or 'comment',
            'validation':'agrees' if choice=='A' and self._has_model_score() else 'uncertain' if choice=='E' else 'pending_review',
            'status':'agreed' if choice=='A' and self._has_model_score() else 'pending_human_review',
            'preferred_level':int(preferred[1]) if preferred else None,'independent_validation':False,
            'model_result_revision':(self.suggestion or {}).get('revision'),'automatic_reassessment':False}
        if estimate_only:
            self.participant_review.update(
                validation='respondent_agrees_with_estimate' if choice=='A' else 'respondent_disagrees_with_estimate' if choice in {'B','C','D'} else 'respondent_uncertain_about_estimate',
                status='pending_human_review',model_estimate=True)
            self.stage='review_addition';self.review_step='estimate_reason'
            prompt=('What led you to agree with this estimate?' if choice=='A' else
                    'What makes you disagree? Which score seems closer, and why?' if choice in {'B','C','D'} else
                    'What leaves you uncertain about this estimate?')
            self._assistant(prompt,act='review_addition')
            return
        if choice=='A' and self._has_model_score():
            self.stage='review_addition';self.review_step='result_reason'
            self._assistant('What in the summary best matches your situation?',act='review_addition')
            return
        if choice=='A' or (not self._has_model_score() and empty):
            self.stage='ended';self.participant_review_completed=True
            if not self._has_model_score():self.participant_review.update(validation='completed_without_numeric_result',status='completed_without_numeric_result')
            self._assistant('Thank you. Your validation is recorded separately from the provisional result. Download a copy if you would like to keep it.',act='end')
            return
        config=specification()['review'][flow_key(self.profile,self.depth)]
        question=(config['higher'] if choice=='C' else
            'Why do you think the level should be lower? What evidence or limitation should be considered?' if choice=='D' else
            'What important information is missing from the explanation?' if choice=='B' else
            'Which part of the explanation or scale leaves you uncertain? You can also say you have nothing to add.')
        self.stage='review_addition';self.review_step='explanation'
        self._assistant(question,act='review_addition')

    def show_case(self, text, card):
        self.revision += 1
        self._user(text,False,'example_request')
        if card is None:
            self._assistant('An illustrative example is unavailable right now. We can continue in general.',act='example_unavailable')
            return
        exposure={'id':f'x{len(self.exposures)+1}', 'kind':'illustrative_case',
            'source_id':card['id'], 'source':deepcopy(card.get('source',{})),
            'source_status':card.get('source_status','illustrative_source_record'),
            'source_verification':card.get('source_verification','not_independently_verified'),
            'unknowns':deepcopy(card.get('unknowns',[])), 'text':card['text'],
            'revision':self.revision,'prior_knowledge':False,'actual_activity':False}
        self.exposures.append(exposure)
        self._assistant('Illustrative example only. '+card['text']+
            ' Unknowns: '+'; '.join(exposure['unknowns'])+'. This example does not establish an operation in your city or your prior experience. What thoughts does it raise for you?', self.objective, 'supplied_example')

    def send(self, text, client, indicator_client=None, score_client=None):
        from .execution_trace import TurnTrace, active, enabled, snapshot
        recorder = TurnTrace(self) if enabled(self) else None
        trace_token = active.set(recorder)
        observed_before = snapshot(self) if recorder else None
        before_id = len(self.messages)
        before_state = {'stage':self.stage,'objective':self.objective,'profile':self.profile,'revision':self.revision}
        started = time.monotonic()
        self._last_decision = {}
        error = None
        try:
            return self._send(text, client, indicator_client, score_client)
        except Exception as exc:
            from .exception_diagnostics import report, category
            report(exc,stage='controller.failure',operation='ChatSession.send',provider=getattr(client,'provider',None))
            error = category(exc)
            raise
        finally:
            self._last_decision.setdefault('latency_seconds', round(time.monotonic()-started, 3))
            self._trace(before_id, before_state, error)
            if recorder and not self.withdrawn:
                recorder.finish(observed_before, before_id, error)
            active.reset(trace_token)

    def _send(self, text, client, indicator_client=None, score_client=None):
        if self.stage == 'ended': raise ValueError('This conversation has ended.')
        self.revision += 1
        intent = direct_intent(text)
        if self.architecture_v2 and intent is None and _declines_assessment(text):intent='decline_assessment'
        if self.architecture_v2 and intent is None and _requests_finish(text):intent='stop'
        if (intent is None and not self.inference_configuration.get('studio_unified_citizen')
                and self.profile=='citizen' and self.stage=='conversation'
                and self.objective!='citizen_duration' and re.search(
                    r'\b(?:switch|change|shorten|lengthen)\b|\b(?:interview|conversation)\s+(?:style|depth)|\b(?:shorter|longer|extended) (?:interview|conversation)\b',text,re.I)):
            preference=citizen_depth_choice(text)
            if preference:intent=preference[0]
        retry_row = None
        if intent == 'retry':
            retry_row=next((m for m in self.respondent_messages()
                            if m['id']==self.failed_turn_id and
                            (self.architecture_v2 or m.get('objective_id')==self.objective)),None)
            self._user(text,False,'retry_request')
            if retry_row is None:
                self._assistant('There is no failed answer waiting to retry. You can continue or finish.',act='recovery')
                return
            text=retry_row['text']
        elif self.failed_turn_id and intent is None:
            # Resending the same retained answer is also an idempotent retry.
            retry_row=next((m for m in self.respondent_messages() if m['id']==self.failed_turn_id
                            and (self.architecture_v2 or m.get('objective_id')==self.objective)
                            and m['text']==text),None)
        if intent == 'withdraw':
            bank,depth,synthetic,assisted,corpus = self.bank,self.depth,self.synthetic,self.assisted,self.corpus
            self.__init__(bank,depth,synthetic,assisted,corpus)
            self.messages = []
            self.withdrawn = True
            self.stage = 'ended'
            self.stop_reason = 'respondent_withdrawal'
            self._assistant('Your temporary conversation content has been cleared. Previously downloaded copies remain with whoever downloaded them.', act='withdrawal')
            return
        if intent == 'pause':
            self._user(text, False, 'pause')
            self._paused_stage = self.stage
            last_prompt=next((m for m in reversed(self.messages[:-1]) if m.get('role')=='assistant'
                              and m.get('act') in {'question','authored_fallback'}),None)
            pending=getattr(self,'pending_question',None) or {}
            self._paused_prompt={'objective':self.objective,'text':pending.get('text') if pending.get('objective_id')==self.objective else (last_prompt.get('text') if last_prompt else None)}
            self.stage = 'paused'
            self._assistant('We can pause here. Progress remains temporary; download a copy if you need to leave. Say “continue” when you are ready.', act='pause')
            return
        if self.architecture_v2 and intent=='decline_assessment' and self.stage not in {'review','review_addition','ended'}:
            self._user(text,False,'assessment_declined')
            self.stage='ended'; self.stop_reason='assessment_declined'
            self.interview_termination_reason='assessment_declined'
            self._assistant(self._localized('We can finish without an automatic readiness assessment. Your recorded answers remain unchanged.',
                'Μπορούμε να ολοκληρώσουμε χωρίς αυτόματη αξιολόγηση ετοιμότητας. Οι καταγεγραμμένες απαντήσεις σας παραμένουν ως έχουν.'),act='end')
            return
        if self.stage == 'scope_change' and intent not in {'stop','withdraw'}:
            self._user(text,False,'unresolved_scope')
            self._assistant('Please download this scoped conversation if you need it, then use New conversation for the new perspective or object.',act='scope_clarification')
            return
        if self.stage == 'paused':
            self._user(text, False, 'resume')
            self.stage = self._paused_stage or 'conversation'
            saved=self._paused_prompt or {}
            if saved.get('objective')==self.objective and saved.get('text'):
                prompt=saved['text']
            else:
                node=self.fn.current(self.profile,self.depth,self.objective)
                prompt=node['canonical_question'] if node else 'You can continue the review or stop.'
            self._assistant('Welcome back. '+prompt, self.objective)
            self._paused_prompt=None
            return
        if (self.profile=='citizen' and self.objective=='drone_explanation' and self.stage=='conversation'
                and (educational_choice(text)=='finish' or intent=='stop')):
            self._educational_exit(text)
            return
        if intent == 'stop':
            mixed=bool(re.search(r"\b(?:but|however|although)\b|[,;].{8,}",text,re.I)) and not _summary_no_change(text)
            self._user(text, mixed, 'answer' if mixed else 'stop',
                       evidence_status='candidate_unreviewed' if mixed else 'interaction_only')
            if self.stage in {'review', 'review_addition'} or (self.stage=='summary' and not self.architecture_v2):
                self.stage = 'ended'
                self.participant_review_completed=False
                self._assistant('We can stop here. Download a copy if you would like to keep it.', act='end')
            else:
                self.partial=True
                self.finish('respondent_finish_partial', score_client)
            return
        if self.architecture_v2 and self.stage=='conversation' and self.profile and _requests_assessment_result(text):
            plain_request=bool(re.fullmatch(r"(?:can i have|get|see) (?:my )?(?:score|result|readiness level)(?: now| please)?|"
                r"i would like to see my readiness level|i (?:just )?(?:want|need) (?:my |the )?(?:score|result|readiness level)(?: now| please)?|"
                r"(?:please )?(?:show|give) me my (?:score|result|readiness level)|"
                r"(?:θα ήθελα να )?(?:δω|πάρω|έχω) (?:το )?(?:αποτέλεσμα|επίπεδό μου|βαθμολογία μου)",
                ' '.join(text.casefold().split()).rstrip('.!?')))
            self._user(text,evidence=not plain_request,act='assessment_request' if plain_request else 'answer',
                       evidence_status='interaction_only' if plain_request else 'respondent_provided')
            self.partial=True
            self.finish('respondent_requested_assessment',score_client)
            return
        if self.stage=='summary' and _declines_assessment(text):
            self._user(text,False,'assessment_declined')
            self.stage='ended'
            self._assistant('We have finished without preparing an automatic readiness assessment. Your recorded answers remain available in this session.',act='end')
            return
        if self.pending_comparison:
            match = re.match(r'^\s*(?:(?:i prefer|option|wording)\s+)?(?:the\s+)?(1|2|first|second|neither|no preference|either)\b(?:\s+(?:one|wording|option))?[.!,:;\s]*(.*)$', text, re.I | re.S)
            if not match:
                self._user(text, False, 'preference_clarification')
                self._assistant('You may choose 1, 2, neither, or no preference. You can also add a separate answer after your choice.', act='preference')
                return
            choice, rest = match.groups()
            choice={'first':'1','second':'2','either':'no preference'}.get(choice.lower(),choice.lower())
            comparison = self.pending_comparison
            comparison.update(choice=choice.lower(), response_revision=self.revision,
                response_id=self._user(match.group(1), False, 'preference')['id'], training_eligible=False)
            self.preferences.append(comparison)
            self.pending_comparison = None
            self._assistant('Thank you. That preference is feedback about wording only.', act='preference_acknowledgement')
            if not rest.strip(): return
            comparison['response_text'] = text
            if re.match(r'^(because|it (?:is|feels)|clearer|shorter|easier)\b',rest,re.I) and re.search(r'\balso[,: ]+',rest,re.I):
                parts=re.split(r'\balso[,: ]+',rest,maxsplit=1,flags=re.I)
                comparison['reason']=parts[0].strip()
                rest=parts[1].strip()
            if re.match(r'^(because|it (?:is|feels)|clearer|shorter|easier)\b',rest,re.I) and 'my answer:' not in rest.lower():
                comparison['reason'] = rest
                return
            if 'my answer:' in rest.lower():
                cut=rest.lower().index('my answer:')
                comparison['reason']=rest[:cut].strip()
                rest=rest[cut+len('my answer:'):].strip()
            text = rest
        if self.pending_explanation:
            pending=self.pending_explanation
            self._user(text,False,'explanation_permission')
            kind=literal_answer(text)
            if kind is None and intent not in {'skip','advance'}:
                request=self._request(text);request['fn']['response_type']='permission';request['fn']['allowed_objectives']={}
                try:
                    response=self._generate(client,request)
                    kind=(response.get('interpretation') or {}).get('answer_kind')
                except (AssessmentError,httpx.HTTPError):kind='uncertain'
            if kind=='yes':
                self._assistant(pending['text'],act='supplied_information')
                self.exposures.append({'id':f'x{len(self.exposures)+1}','kind':'permissioned_explanation','text':pending['text'],
                    'source':pending['source'],'prior_knowledge':False,'revision':self.revision})
            self.pending_explanation=False
            current=self.fn.current(self.profile,self.depth,pending['goal'])
            if current and pending['goal'] not in self.fn.coverage:self._ask_fn(current)
            else:self._route_fn(indicator_client,score_client)
            return
        if intent in {'short', 'extended'} and not self.inference_configuration.get('studio_unified_citizen'):
            if self.objective=='citizen_duration':
                self._duration_turn(text)
                return
            row=self._user(text,False,'depth_preference')
            if self.stage!='conversation' or self.profile not in {None,'citizen'}:
                self._assistant('The interview version and result scale stay with this record. You can continue the current question or review; use New conversation to choose a different citizen interview version.',act='depth_notice')
                return
            if self.profile:
                self._select_depth(intent,'participant_change',row['id'])
                self._assistant('We will use the '+('shorter' if intent=='short' else 'more detailed')+' interview style. Earlier answers are retained.',act='depth_acknowledgement')
                self._route_fn(indicator_client,score_client)
            else:
                self.depth=intent
                self._assistant(PERSPECTIVE,'perspective')
            return
        if intent == 'scale':
            self._user(text, False, 'methodology_request')
            if not self.profile:
                self._assistant('There are different scales for personal views, an organisation, and a technology. Which perspective would you like to discuss?', 'perspective')
                return
            self.exposures.append({'id': f'x{len(self.exposures)+1}', 'kind': 'reference_scale', 'revision': self.revision, 'prior_knowledge': False})
            self._assistant('The summary considers the meaning of your answers, with opinion and actual activity kept distinct. The full readiness scale is shown below. This is a provisional profile judgment, not an overall societal SRL. This exposure is recorded.', act='methodology')
            return
        if intent == 'topic' and not self.architecture_v2:
            self._user(text, False, 'change_topic')
            self._assistant('Of course. What issue would you prefer to use as an example for this point?', self.objective)
            return
        if intent == 'back':
            self._user(text, False, 'back')
            earlier = self.respondent_messages() if self.architecture_v2 else self.active_evidence()
            if earlier:
                self.pending_correction = earlier[-1]['id']
                self._assistant('What would you like to change about this earlier point: “' + earlier[-1]['text'] + '”?', act='correction')
            else: self._assistant('We are at the beginning. ' + PERSPECTIVE, 'perspective')
            return
        if self.pending_correction == 'clarify':
            if self.stage == 'summary' and _requests_assessment_result(text):
                unresolved=self._unresolved_summary_correction()
                explicit_no_correction=_summary_no_change(text) or bool(re.search(r'\bno corrections?\b',text,re.I))
                if unresolved and explicit_no_correction:
                    self._discard_unresolved_summary_corrections()
                    unresolved=False
                if unresolved:
                    self._user(text,False,'assessment_request')
                    self._assistant('An answer marked for correction is still unresolved. Would you like to clarify that answer, or leave the original wording and finish without an assessment?',act='correction')
                    return
                self.pending_correction=None
                self._user(text,False,'assessment_request')
                self._report(indicator_client,score_client)
                return
            if self.stage == 'summary' and _summary_no_change(text):
                if self._unresolved_summary_correction():
                    self._discard_unresolved_summary_corrections()
                self.pending_correction = None
                self._user(text, False, 'summary_review')
                self._report(indicator_client, score_client)
                return
            target = self._correction_target(text)
            if target:
                self._apply_correction(target, text)
                return
            self._user(text, False, 'correction_clarification')
            attempts = self.visits.get('correction_clarification', 0) + 1
            self.visits['correction_clarification'] = attempts
            if attempts == 1:
                self._assistant('Which point should I change: your perspective, city or area, organisation responsibilities, or technical object? Please include what it should say.', act='correction')
            else:
                self.pending_correction = None
                if self.stage == 'summary':
                    self._assistant('I could not link that correction to an earlier point, so I have not changed the original answers. You can continue or use “go back” to edit a specific answer.', act='summary')
                else:
                    self._assistant('I could not link that correction to an earlier point, so the original answer remains. You can use “go back” to edit a specific answer or continue.', self.objective, 'correction')
            return
        if self.stage == 'summary' and not self.pending_correction:
            explicit_no_correction=_summary_no_change(text) or bool(re.search(r'\bno corrections?\b',text,re.I))
            confirmation=(explicit_no_correction or not bool(re.search(r'\b(?:actually|i meant|i mean|to correct|correction|instead)\b',text,re.I))
                if self.architecture_v2 else bool(re.fullmatch(r'(yes|looks right|no changes|continue|show the result|show summary|okay|ok|that is right)[.! ]*',text,re.I) or _summary_no_change(text) or _requests_assessment_result(text)))
            substantive_correction=(not confirmation and bool(re.search(
                r'\b(?:actually|i meant|i mean|to correct|correction|instead)\b',text,re.I)))
            self._user(text,substantive_correction,'correction' if substantive_correction else 'assessment_request' if _requests_assessment_result(text) else 'summary_review',
                       evidence_status='candidate_unreviewed' if substantive_correction else 'interaction_only')
            if confirmation:
                self._report(indicator_client, score_client)
                return
            self.pending_correction = 'clarify'
            self._assistant('Which earlier point should I correct, and what should it say? You can also continue without a correction.', act='correction')
            return
        if self.pending_correction and self.pending_correction!='clarify':
            target=next((m for m in (self.respondent_messages() if self.architecture_v2 else self.active_evidence())
                         if m['id']==self.pending_correction),None)
            if target:self._apply_correction(target,text)
            else:self.pending_correction=None
            return
        if self.stage in {'review','review_addition'}:
            self._fn_review(text,score_client,client)
            return
        if self.pending_correction == 'clarify' and re.fullmatch(r'(no changes|continue)[.! ]*', text, re.I):
            self.pending_correction = None
            self._user(text, False, 'summary_review')
            self._report(indicator_client, score_client)
            return
        if self.architecture_v2 and hasattr(client,'natural_turn') and (intent in {'simplify','topic','example'} or (self.profile is None and self.objective == 'perspective')):
            from .natural_turn import run_turn
            return run_turn(self,text,client,indicator_client,score_client,
                            administrative=self.profile is None,
                            preserve_answer=self.profile is None and self.objective == 'perspective')
        if intent == 'simplify' and self.objective in {'perspective','area','citizen_duration','drone_recognition','drone_description','organisation_context','technical_role'}:
            self._user(text, False, 'simplification')
            question = {
                'perspective': 'Are you answering for yourself, an organisation, or a technology?',
                'area': 'Which city or broad area should we discuss? You can say you prefer not to answer.',
                'citizen_duration': 'Would you prefer the short or extended conversation? If unsure, we can use the short style.',
                'drone_recognition': 'Do you know what a drone is?',
                'drone_description': 'How would you describe a drone in your own words?',
                'organisation_context': 'What kind of organisation are you speaking for? Its name is not needed.',
                'technical_role': 'What technical work do you do with drones?',
            }[self.objective]
            self._assistant(question, self.objective)
            return
        if intent == 'simplify':
            self._user(text, False, 'simplification')
            request = self._request(text)
            request['simplification'] = True
            try:
                result = self._generate(client, request)
                if result.get('_quality_issues'):
                    self._assistant(self._fallback_question(text), self.objective, 'authored_fallback')
                else:
                    self._assistant(result['message'], self.objective)
            except (AssessmentError, httpx.HTTPError):
                self._last_decision['fallback_used'] = True
                self._assistant('I could not rephrase that just now. You can leave this question open, change topic or finish.', act='failure')
            return
        if self._onboarding_answer(text):
            from .execution_trace import emit
            emit('route',data={'path':'admin','reason':'controller_profile_selection'},component='chat_session._onboarding_answer')
            return
        if intent in {'skip','advance'}:
            self._fn_turn(text,client,indicator_client,score_client,skipped=True)
            return
        limits=self.limits
        if ((limits['turns'] is not None and len(self.respondent_messages() if self.architecture_v2 else self.active_evidence())>=limits['turns'])
                or (limits['processing_seconds'] is not None and sum(m['wall_seconds'] for m in self.metrics)>=limits['processing_seconds'])
                or (limits['calls'] is not None and self.calls+4>limits['calls'])):
            self._user(text,True)
            self.failures.append({'stage':'chat_turn','code':'budget','category':'operational_limit','revision':self.revision})
            self.partial=True
            self.finish('operational_limit_partial', score_client)
            return
        if intent == 'comparison':
            self._user(text,False,'comparison_request')
            request=self._request('',comparison=True)
            try: result=self._generate(client,request)
            except (AssessmentError,httpx.HTTPError):result={}
            node=self.fn.current(self.profile,self.depth,self.objective)
            variants=result.get('variants') or [node['canonical_question'], 'What would you want me to understand about this point?']
            self.pending_comparison={'objective_id':self.objective,'context_revision':self.revision,
                'variants':[{'response_id':f'v{self.revision}-{i}','text':t} for i,t in enumerate(variants)],
                'display_order':[f'v{self.revision}-{i}' for i in range(2)],'semantic_review':'pending','training_eligible':False}
            self._assistant('Which wording do you prefer, 1 or 2? You can also say neither or no preference.',act='preference')
            return
        self._fn_turn(text,client,indicator_client,score_client,retry_row=retry_row)

    def response_options(self):
        if self.pending_correction or self.pending_explanation or self.pending_comparison or self.failed_turn_id:
            return []
        if self.stage=='conversation':
            if self.objective=='perspective':return letter_options(PERSPECTIVE)
            if self.profile=='citizen' and self.objective=='citizen_duration':
                return [{'value':'short','label':'Short — focused on the most relevant issues'},
                        {'value':'extended','label':'Extended — explores selected issues in more depth'}]
            if self.profile=='citizen' and self.objective=='drone_explanation':return letter_options(EDUCATIONAL_OPTIONS)
        if self.stage=='review' and self.review_step=='self_assessment' and self._has_numeric_result():
            anchors=self._rubric()['anchors']
            return [{'value':str(anchor['level']),'label':f"{anchor['level']} — {anchor.get('label','')}"}
                    for anchor in anchors] + [{'value':'unsure','label':'I am not sure'}]
        if self.stage=='review' and self._has_numeric_result():
            config=specification()['review'][flow_key(self.profile,self.depth)]
            return [{'value':key,'label':label} for key,label in zip('ABCDE',config['choices'])]
        return []

    def view(self):
        feedback_messages=question_feedback_messages(self.messages)
        participant_messages = [{key:message[key] for key in ('id','role','text','act','resource','scale','in_reply_to','active','question_feedback_eligible','question_feedback_number') if key in message}
                                for message in feedback_messages]
        educational_exit=self.stop_reason=='ended_early_after_recognition'
        result=self.suggestion or {}
        if self.withdrawn: interview_status='withdrawn'
        elif self.stage=='paused': interview_status='paused'
        elif self.stage=='assessment_pending': interview_status='participant_concluded' if self.partial else 'naturally_completed'
        elif self.stage in {'review','review_addition','summary'}:
            interview_status='participant_concluded' if self.partial or self.interview_termination_reason=='respondent_finish_partial' else 'naturally_completed'
        elif self.stage=='ended' and str(self.stop_reason or '').startswith(('operational','failed')): interview_status='operationally_interrupted'
        elif self.stage=='ended': interview_status='participant_concluded'
        else: interview_status='ongoing'
        if self.stage=='assessment_pending': assessment_status='pending'
        elif result.get('status')=='suggested': assessment_status='validated_provisional_score'
        elif result.get('status')=='abstained': assessment_status='scientific_abstention'
        elif result.get('status')=='unavailable': assessment_status='technical_or_permission_failure'
        elif self.stop_reason=='assessment_declined': assessment_status='explicitly_declined'
        else: assessment_status='not_initiated'
        review_value=(self.participant_review or {}).get('status')
        if not result or assessment_status in {'pending','not_initiated'} or (
                assessment_status=='technical_or_permission_failure' and not self.participant_review_completed):
            review_status='not_available_yet'
        elif review_value in {'agreed','disagreed','uncertain','declined','incomplete',
                              'completed_without_numeric_result','comment_recorded_without_numeric_result'}: review_status=review_value
        elif self.stage=='ended' and not self.participant_review_completed: review_status='incomplete'
        elif self.stage=='ended' and self.participant_review_completed and not self.participant_review: review_status='declined'
        else: review_status='awaiting_review'
        def duration_seconds(start,end=None):
            try:
                first=datetime.fromisoformat(start);last=datetime.fromisoformat(end) if end else datetime.now(timezone.utc)
                return max(0,round((last-first).total_seconds(),1))
            except (TypeError,ValueError):return None
        operational_metrics={'interview_elapsed_seconds':duration_seconds(self.started_at),
            'active_participation_seconds':None,
            'substantive_exchanges':sum(1 for row in self.respondent_messages() if row.get('active',True)
                and row.get('evidence_status') in {'respondent_provided','candidate_unreviewed'}),
            'time_to_assessment_seconds':duration_seconds(self.started_at,self.assessment_started_at) if self.assessment_started_at else None,
            'assessment_duration_seconds':duration_seconds(self.assessment_started_at,self.assessment_completed_at) if self.assessment_started_at and self.assessment_completed_at else None,
            'participant_review_status':review_status}
        result = {'mode': SCHEMA, 'privacy_contract':self.privacy_contract, 'stage': self.stage, 'profile': self.profile,
                'language':self.context.get('language','en'),
                'response_options':self.response_options(),
                'answer_processing': {'status':'retry_required' if self.failed_turn_id else 'ready',
                                      'evidence_id':self.failed_turn_id},
                'operational_metrics':operational_metrics,
                'messages': deepcopy(participant_messages), 'pending_comparison': deepcopy(self.pending_comparison),
                'summary': self._summary() if self.stage in {'summary','review','review_addition'} or (self.stage=='ended' and self.participant_review and not self.partial) else [],
                'scale': self._rubric() if self.profile and not educational_exit and (self.stage in {'review','review_addition','ended'} or any(e.get('kind')=='reference_scale' for e in self.exposures)) else None,
                'suggestion': deepcopy(self.suggestion), 'self_assessment_available':self.stage=='review' and bool(self.profile) and self._has_numeric_result(), 'participant_review': deepcopy(self.participant_review),
                'reviewer_feedback':deepcopy(self.reviewer_feedback),
                'question_feedback':question_feedback_records(self.messages,self.question_feedback),
                'initial_suggestion': deepcopy(self.initial_results[0]['suggestion']) if self.initial_results and self.participant_review else None,
                'assisted': self.assisted,
                'completion': {'conversation': interview_status=='naturally_completed' or
                               (interview_status=='participant_concluded' and not self.partial), 'partial':self.partial,
                               'interview_status':interview_status,
                               'assessment_status':assessment_status,
                               'participant_review_status':review_status,
                               'termination_reason':self.interview_termination_reason or self.stop_reason,
                               'interview_termination_reason':self.interview_termination_reason or self.stop_reason,
                               'conversation_completion':('participant_requested_early_termination' if self.partial and self.interview_termination_reason=='respondent_finish_partial' else
                                   'natural_methodological_completion' if not self.partial and self.interview_termination_reason in {'fn_goals_explored','fn_goals_explored_with_uncertainty','model_led_conclusion'} else
                                   'other_or_not_completed'),
                               'participant_review_completed':self.participant_review_completed,
                               'methodological_progression':('retrospective_review_required' if self.architecture_v2 else
                                   ('incomplete' if not self.profile or (self.fn.model_led_unconsidered_stages(self.profile,self.depth,self.concerns) if self.fn.strategy=='model_led_fn' else self.fn.next(self.profile,self.depth,self.concerns)) else 'goals_explored')),
                               'evidence_sufficiency': 'unassessed' if educational_exit else (self.suggestion or {}).get('evidence_sufficiency', 'pending_after_new_evidence' if self.initial_results else 'not_judged'),
                               'participant_review': 'provided' if self.participant_review else 'not_provided',
                               'review': (self.participant_review or {}).get('status', 'not_reviewed')}}
        if self.inference_configuration.get('studio_unified_citizen'):
            result['interview_policy'] = 'unified_adaptive'
        else:
            result.update(depth=self.depth,
                          citizen_depth=self.depth if self.profile=='citizen' else None,
                          depth_selection=deepcopy(self.depth_selection),
                          depth_history=deepcopy(self.depth_history))
        return result

    def export(self):
        progression=self.fn.export(self.profile,self.depth,self.concerns,
                                   model_led=self.fn.strategy=='model_led_fn')
        objective_coverage=[{'objective_id':stage['id'],'status':stage['status'],
            'evidence_ids':list(dict.fromkeys(eid for goal in stage['goals'] for eid in goal['evidence_ids'])),
            'readiness_inferred':False} for stage in progression['stages']]
        if self.fn.strategy=='model_led_fn':
            for item,stage in zip(objective_coverage,progression['stages']):
                item['status']=stage['methodological_status']
        return {**self.view(), 'messages':question_feedback_messages(self.messages), 'schema_version': SCHEMA, 'policy_version': POLICY,
                'classification': 'synthetic' if self.synthetic else 'unlabelled_not_verified',
                'model_provenance':deepcopy(self.model_provenance),
                'inference_configuration':deepcopy(self.inference_configuration),
                'fn_interview':progression,
                'objective_coverage':objective_coverage,'routing_events':deepcopy(self.routing_events),
                'training_eligible': False, 'context': deepcopy(self.context),
                'evidence_revision': self.revision, 'annotations': deepcopy(self.annotations),
                'conversation_focus':self.conversation_focus,
                'assessment_evidence_review':deepcopy(self.assessment_evidence_review),
                'priorities':deepcopy(self.priorities),
                'priority_history':deepcopy(self.priority_history),
                'objectives': self._all_objectives(), 'information_exposures': deepcopy(self.exposures),
                'response_preferences': deepcopy(self.preferences), 'initial_results': deepcopy(self.initial_results),
                'concern_projection':deepcopy(self.concern_projection),
                'individual_indicator_assessments': {'status':'not_run' if not self.indicator_results else 'completed_or_abstained',
                    'result_type':'optional profile-specific indicator statement assessment',
                    'participant_reviewed':False,'results':deepcopy(self.indicator_results)},
                'indicator_projection': {'participant_reviewed': False,
                    'result_type':'legacy alias for individual_indicator_assessments; not concern candidate mapping',
                    'candidate_mapping_field':'concern_projection',
                    'results': deepcopy(self.indicator_results),
                    'coverage': [{'indicator_id': i['id'], 'status': next((r['status'] for r in self.indicator_results if r['indicator_id']==i['id']), 'explored_unmatched' if any(i['id'] in a['indicator_ids'] and a['evidence_id'] in {m['id'] for m in self.active_evidence()} for a in self.annotations) else 'not_explored'),
                        'evidence_ids': [a['evidence_id'] for a in self.annotations if i['id'] in a['indicator_ids'] and a['evidence_id'] in {m['id'] for m in self.active_evidence()}]} for i in self.bank['indicators']]},
                'concern_ledger': deepcopy(self.concerns), 'reviewer_feedback':deepcopy(self.reviewer_feedback),
                'question_feedback':question_feedback_records(self.messages,self.question_feedback),
                'stop_reason': self.stop_reason, 'failures': deepcopy(self.failures), 'observable_metrics': deepcopy(self.metrics),
                'limits': self.limits, 'overall_srl': None, 'retention': 'temporary_memory_download_required',
                'source_versions': {'interview_version': self.source_register['version'], 'interview_sources':self.source_register['sources'],
                                    'workbook_source':self.bank['source'], 'bank_version':self.bank.get('bank_version')}}
