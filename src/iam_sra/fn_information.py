"""Pure information-request classification and bounded FN explanation helpers.

Participant wording is screened before these functions are called. Returned
explanations are informational only; ChatSession owns exposure/state changes.
"""
import re

def information_request_text(answer):
    """Return the participant's actual request clause(s), excluding nearby concerns.

    A mixed answer may mention an uncertainty about one topic and ask a direct
    question about another. Only the addressed request should drive the
    explanation response.
    """
    text=(answer or '').strip()
    if not text:
        return ''
    sentences=re.split(r'(?<=[.!?;])\s+|\n+',text)
    segments=[]
    for sentence in sentences:
        segments.extend(re.split(
            r',\s*(?:and\s+)?(?=(?:could you|can you|would you|please|what\b|who\b|where\b|why\b|is there\b|are there\b|give me an example))',
            sentence,flags=re.I))
    explicit=[]
    for segment in segments:
        value=segment.strip(' ,;')
        if not value:
            continue
        if (direct_information_request(value)
                and re.search(r'\b(?:could|can|would) you\b|\bplease\b|\bwhat do you mean\b|'
                              r'\b(?:what|who|how|where|why|when|which|is|are|do|does)\b',value,re.I)):
            explicit.append(value)
    indirect=[segment.strip(' ,;') for segment in segments
        if re.search(r'\b(?:i (?:need|want|would like) to know|i am not sure how|i\'m not sure how|'
                     r'i (?:do not|don\'t) know how|i wonder (?:how|whether|if))\b',segment,re.I)]
    if explicit:
        if any(re.search(r'\b(?:explain|clarify) (?:that|it|this)\b',item,re.I) for item in explicit):
            # A generic "explain that" refers to the immediately preceding
            # uncertainty, but not to unrelated earlier uncertainty.
            tail=' '.join(sentences[-2:])
            referenced=[item for item in indirect if item in tail]
            return ' '.join(referenced+explicit)
        return ' '.join(explicit)
    return ' '.join(indirect)


def information_need_kinds(answer):
    """Map natural, explicit requests to bounded explanations; ignore mere opinions."""
    text=answer.casefold()
    cue_pattern=(r'\b(?:explain|what do you mean|what does .{1,50} mean|don.t understand|'
        r'could you|can you|tell me|would\b|could\b|how (?:does|do|would|is|are)|what (?:are|is|do|does)|'
        r'i (?:would like|want|need) to know|who (?:(?:would|will) )?(?:handles?|receives?)|who is responsible|what happens if|'
        r'not sure how|i (?:do not|don.t) know how|give me an example|why are you asking|why do you ask|'
        r'what would people normally do|does (?:this|that|it|the service)|'
        r'is there|are there)\b')
    # Scope topic detection to the clause containing the request cue. Otherwise
    # a concern/condition elsewhere in the same answer can spuriously trigger
    # unrelated background (for example, "explain who is responsible" plus a
    # separate proposal to compare road transport).
    clauses=[]
    for sentence in re.split(r'[.!?;\n]+',text):
        parts=re.split(r',\s*(?=(?:could you|can you|how\b|what\b|who\b|explain\b|tell me\b|give me\b))',sentence)
        for part in parts:
            clauses.extend(re.split(r'\s+(?:and|but)\s+(?=(?:could you|can you|how\b|what\b|who\b|explain\b|tell me\b|give me\b))',part))
    found=[]
    proposal_list=bool(re.match(r'\s*(?:show|compare|publish|provide|require|ensure|establish|demonstrate)\b',text))
    for clause in clauses:
        if not direct_information_request(clause) and not re.search(
                r'\b(?:i (?:need|want|would like) to know|i am not sure how|i\'m not sure how|'
                r'i (?:do not|don\'t) know how|i wonder (?:how|whether|if))\b',clause):
            continue
        if (not re.search(cue_pattern,clause)
                and not re.match(r'\s*(?:do|does|is|are|has|have)\b',clause)):
            continue
        # A proposed service condition can mention information without asking
        # the interviewer to supply it. Keep those proposals as evidence.
        if re.search(r'\b(?:they|someone|the city|officials?|operators?|providers?)\s+should\s+(?:explain|provide|publish|tell|show)\b',clause):
            continue
        # In a list of conditions for a decision-maker, "explain who is
        # responsible" is a requested safeguard, not a question to the
        # interviewer. A separately addressed request ("could you explain")
        # remains eligible for an answer.
        direct_address=bool(re.search(r'\b(?:could|can) you\b|\bplease explain\b|\bi (?:want|would like) to know\b|\btell me\b',clause))
        if proposal_list and re.match(r'\s*(?:and\s+)?explain\s+(?:who|how|what)\b',clause) and not direct_address:
            continue
        healthcare_request=bool(re.search(r'\b(?:healthcare|medical|medicin\w*|blood|samples?|laboratory|hospital|clinic|lab)\b',clause))
        if re.search(r'\b(?:complaint|complaints|escalat|who handles|who receives|who would (?:handle|receive)|responsib|decision process|'
                     r'how (?:are|is) decisions? (?:made|taken)|who decides)\b',clause):
            found.append('local_process')
        local_activity_request=bool(re.search(r'\b(?:already|currently|local|in [\w-]+(?: city| area)?)\b',clause)
            and re.search(r'\b(?:operate\w*|operation|service|route|deliver\w*)\b',clause))
        if local_activity_request:
            found.append('local_activity')
        if healthcare_request and not local_activity_request:
            if (re.search(r'\b(?:how|example|for instance|what would happen|deliver\w*)\b',clause)
                    and re.search(r'\b(?:samples?|clinic|laboratory|lab|hospital)\b',clause)):
                found.append('sample_delivery_example')
            else:
                found.append('delivery_basics')
        if re.search(r'\b(?:noise|noisy|bird|birds|wildlife|nesting|habitat|environment(?:al)?|emissions?|energy|climate)\b',clause):
            if re.search(r'\b(?:how|what|whether|tested|measure|measured|evidence|tell me|explain|could you|can you|would)\b',clause):
                found.append('noise_wildlife_evidence')
        if re.search(r'\b(?:compar|better than|worse than|regular deliveries|road deliver|vans?\b|trucks?\b)',clause):
            found.append('comparison')
        if re.search(r'\b(?:who (?:(?:would|will) )?(?:handles?|receives?)|who is responsible|complaint|issues if|problems? (?:occur|arise)|accountab|what happens if)\b',clause):
            found.append('accountability')
        if re.search(r'\b(?:drones?|aircraft|fly|flying|pilot)\b',clause):
            if re.search(r'\bhow (?:(?:does|do|can) )?(?:a |the )?drones?\b.*\bwork\b|\bhow it works\b',clause):
                found.append('drone_mechanics')
            elif (re.search(r'\b(?:what is|what are|define|describe) (?:a |an |the )?drone\b',clause)
                    or re.search(r'\bexplain (?:what (?:a |the )?drone is|the term drone)\b',clause)
                    or re.search(r'\bwhat (?:a |an )?drone is\b',clause)):
                found.append('drone_definition')
            elif not healthcare_request:
                found.append('drone_uses' if re.search(r'\b(?:use|used|purpose|application|example|what for)\b',clause)
                             else 'drone_definition')
        if not re.search(r'\b(?:complaint\w*|escalat\w*|who handles|who receives|issues? if|responsib\w*|accountab\w*|decision\w*|'
                         r'noise|noisy|bird|wildlife|nesting|habitat|tested|measure\w*|evidence|healthcare|medical|'
                         r'medicin\w*|blood|sample|clinic|laboratory|lab|hospital|road|deliver|compar\w*|better than|worse than|'
                         r'drones?|aircraft|fly|flying|pilot)\b',clause):
            found.append('clarify_current_question')
    found=list(dict.fromkeys(found))
    if len(found)>1 and 'clarify_current_question' in found:
        found.remove('clarify_current_question')
    return found


def direct_information_request(text):
    """Whether the participant is asking the interviewer for information now."""
    value=(text or '').strip().casefold()
    if not value:
        return False
    return bool('?' in value or re.match(r'^(?:what|who|how|why|where|when|which|is|are|do|does|can|could|would|will|has|have)\b',value) or re.search(
        r'\b(?:could|can|would) you (?:please )?(?:explain|clarify|tell me|give me|describe)\b|'
        r'\bplease (?:explain|clarify|give me an example)\b|'
        r'\bwhat do you mean\b|\bwhy are you asking\b|\bi (?:do not|don.t) understand\b|'
        r'\bi (?:want|would like|need) to know\b|\btell me how\b|\bgive me an example\b',value))


GENERAL_BACKGROUND = {
    'delivery_basics': (
        'Healthcare drones could transport medicines, blood, laboratory samples and other medical supplies. '
        'The precise arrangements depend on the particular service; this does not '
        'establish that such deliveries are operating in your city.'),
    'sample_delivery_example': (
        'As a general example, a healthcare team could arrange for a collected sample to be securely prepared '
        'and carried between a clinic and a laboratory, where it would be received for testing. The exact '
        'handling, route and responsibility would depend on the service. This is an illustrative possibility, '
        'not a claim that such a service operates in your city.'),
    'comparison': (
        'Whether a drone delivery is preferable to road delivery depends on the route and comparable '
        'evidence about travel time, reliability, noise, environmental effects and cost. We cannot '
        'conclude which option is better without that evidence.'),
    'accountability': (
        'For a real service, it is important to establish who receives complaints, who investigates '
        'problems and how responses affect decisions. I do not have verified details about those '
        'responsibilities for a service in your city.'),
    'local_activity': (
        'I do not have verified information establishing that this service operates in your city. '
        'We can keep that as an open question rather than assume a local operation exists.'),
    'drone_definition': (
        'A drone is an aircraft that can fly without a pilot sitting inside it. Drones can have different sizes '
        'and can be used for many different purposes.'),
    'drone_mechanics': (
        'The earlier description only established that a drone flies without a pilot sitting inside it. '
        'I do not have verified technical details here about how a particular model is powered, controlled '
        'or navigated.'),
    'noise_wildlife_evidence': (
        'I do not have verified environmental measurements or evidence of particular wildlife protections for a '
        'healthcare drone service in your city. For a proposed service, useful information could include noise measurements '
        'and nesting-area protections, emissions, energy use, where and when flights would occur, how sensitive wildlife areas were '
        'considered, and how effects would be monitored. Those are questions to investigate, not claims that '
        'protections or tests already exist.'),
    'drone_uses': (
        'Drones can have different sizes and can be used for many different purposes. Healthcare transport is one possible '
        'application discussed in this interview, not evidence that a service operates locally.'),
    'local_process': (
        'I do not have verified information about the actual drone-service decision or complaint process in your '
        'city. For a real service, it would be important to identify who decides, who receives concerns, how they '
        'are investigated and how responses can affect decisions.'),
    'clarify_current_question': (
        'I can clarify the question in simpler terms. If the details are not known to you, it is fine to say so; '
        'that will be recorded as uncertainty rather than treated as a lack of readiness.'),
}


def new_background(answer, previously_supplied):
    """Return bounded, conservative authored background or nothing.

    This is never classified as pre-existing citizen knowledge.
    """
    kinds = [k for k in information_need_kinds(answer) if k not in previously_supplied]
    if not kinds:
        return [], ''
    kinds = kinds[:2]
    return kinds, ' '.join(GENERAL_BACKGROUND[k] for k in kinds)


_ALIASES = {'healthcare_applications': 'delivery_basics', 'other': 'clarify_current_question',
            'accountability': 'local_process'}


def _normal_quote(value):
    return re.sub(r'\W+', ' ', str(value or '').casefold()).strip()


def classify_information_request(text, interpretation=None, goal=None, retrieved=False,
                                 exposures=()):
    """Classify a current request against the screened answer, without mutation."""
    interpretation = interpretation if isinstance(interpretation, dict) else {}
    kind = interpretation.get('information_request')
    quote = interpretation.get('information_request_quote') or ''
    if (kind and (not isinstance(quote, str) or not quote or quote not in text
                  or not information_need_kinds(quote) or not direct_information_request(quote))):
        kind = None
    request_text = information_request_text(text)
    inferred = information_need_kinds(request_text) if request_text and direct_information_request(text) else []
    current_goal = goal or ''
    grounded = None
    if kind:
        tagged = _ALIASES.get(kind, kind)
        quote_categories = {_ALIASES.get(value, value)
                           for value in information_need_kinds(information_request_text(quote or text))}
        valid = tagged in quote_categories
        if quote_categories == {'clarify_current_question'}:
            if current_goal in {'drone_recognition','drone_description','drone_explanation'}:
                valid = tagged == 'drone_definition'
            elif current_goal in {'healthcare_awareness','healthcare_detail','delivery_purpose'}:
                valid = tagged in {'delivery_basics','sample_delivery_example'}
                if (not valid and tagged == 'drone_definition' and re.search(r'\bdrone\b',text,re.I)
                        and re.search(r"\b(?:don't know|do not know|what|explain)\b",text,re.I)):
                    valid = True
            elif (current_goal in {'accountability','decisions','decisions_should'}
                  and tagged in {'local_process','accountability'}
                  and re.search(r'\b(?:complaint\w*|responsib\w*|accountab\w*|decision\w*|who decides|who is involved)\b',text,re.I)):
                valid = True
        if valid:
            grounded = tagged
    if grounded and inferred == ['clarify_current_question']:
        inferred = []
    categories = list(dict.fromkeys(_ALIASES.get(value,value)
        for value in ([grounded] if grounded else []) + inferred))[:2]
    if categories and categories[0] in {'clarify_current_question','other'}:
        if current_goal in {'drone_recognition','drone_description','drone_explanation','drone_uses'}:
            if re.search(r'\bhow (?:does|do|can) (?:a |the )?(?:drone|it)\b.*\bwork\b',text,re.I):
                categories[0]='drone_mechanics'
            elif re.search(r'\b(?:drone|what do you mean|don.t understand|explain|example)\b',text,re.I):
                categories[0]='drone_definition'
        elif current_goal in {'healthcare_awareness','healthcare_detail','delivery_purpose'} and re.search(
                r'\b(?:healthcare|medical|hospital|medicine|blood|sample|example|use)\b',text,re.I):
            categories[0]='delivery_basics' if not re.search(r'\bexample\b',text,re.I) else 'sample_delivery_example'
        elif current_goal in {'accountability','decisions','decisions_should'} and re.search(
                r'\b(?:complaint\w*|responsib\w*|accountab\w*|decision\w*|who decides|who is involved)\b',text,re.I):
            categories[0]='local_process'
    if not categories and retrieved and ('?' in text or re.search(r'\b(?:explain|tell me|what|how|could you|can you)\b',text,re.I)):
        categories = ['clarify_current_question']
    explicit_definition = bool(re.search(
        r'\b(?:what is|what are|what do you mean by|define|describe) (?:a |an |the )?drone\b|'
        r'\bwhat (?:a |the )?drone is\b|\bexplain what (?:a |the )?drone is\b',text,re.I))
    if current_goal in {'drone_recognition','drone_description','drone_explanation'} and re.search(
            r'\b(?:explain|clarify|example|what do you mean)\b',request_text,re.I):
        explicit_definition = True
    if not explicit_definition:
        categories = [category for category in categories if category != 'drone_definition']
    request_quote = quote or request_text or text
    key = _normal_quote(request_quote)
    duplicate = bool(key and any(_normal_quote(item.get('request_quote')) == key
        and set(item.get('categories',[])) & set(categories)
        for item in exposures if isinstance(item,dict)))
    return {'categories': categories, 'request_quote': request_quote, 'duplicate': duplicate}


def select_information_responses(categories, retrieved=None, exposures=(), goal='',
                                 current_question='', city='', request_text=''):
    """Return bounded explanations and provenance hints; do not mutate a session."""
    retrieved = retrieved if isinstance(retrieved,dict) else None
    exposure_rows = [item for item in exposures if isinstance(item,dict)]
    supplied_sentences = {_normal_quote(sentence) for item in exposure_rows
        for sentence in re.split(r'(?<=[.!?])\s+',item.get('text','')) if sentence.strip()}
    supplied_categories = {category for item in exposure_rows for category in item.get('categories',[])}
    responses=[]
    for category in list(dict.fromkeys(categories))[:2]:
        answer=GENERAL_BACKGROUND.get(category)
        source_used=False
        if retrieved and len(categories)==1:
            fresh=[sentence for sentence in re.split(r'(?<=[.!?])\s+',retrieved.get('text',''))
                   if sentence.strip() and _normal_quote(sentence) not in supplied_sentences]
            if fresh: answer=' '.join(fresh);source_used=True
        repeated=category in supplied_categories
        if category in {'local_process','local_activity'} and repeated:
            answer='I still do not have verified details about that local process or service.';source_used=False
        elif category=='noise_wildlife_evidence' and repeated:
            answer='I still do not have verified environmental measurements or local monitoring details.';source_used=False
        if not retrieved and category=='drone_mechanics':
            answer=('The earlier description only established that a drone flies without a pilot sitting inside it. '
                    'I do not have verified technical details here about how a particular model is powered, controlled or navigated.')
        if not retrieved and category=='clarify_current_question':
            area=city or 'your area'
            if re.search(r'\b(?:why are you asking|why do you ask)\b',request_text,re.I):
                answer=('I ask to understand what people know, have experienced and would want considered. There are no right answers, '
                        'and I am not assuming a drone service operates in '+area+'.')
            elif goal in {'decisions','decisions_should','meaningful'}:
                answer=('I mean who might be involved in deciding whether a healthcare drone service is introduced, and how people affected '
                        'could share their views. I do not have verified information about the actual process in '+area+'. It is fine to say you do not know.')
            elif goal in {'conditions','requirements_open'}:
                answer='I am asking what, if anything, you would want changed, added or required before a service became regular. You can say you would require nothing or that you are unsure.'
            elif goal=='evaluation_evidence':
                answer='I mean what information or experience would help you judge whether a proposed service is useful and compare its effects with alternatives. It is fine to say you do not know yet.'
            elif goal=='opportunity':
                answer='I mean whether you have ever had a real chance or invitation to share your views about this kind of decision. A hypothetical future opportunity is different from past participation.'
            elif goal=='participation':
                answer='I am asking what you actually did on that occasion. If nothing happened or you would rather not describe it, you can say so.'
            elif goal=='meaningful':
                answer='By participation, I mean having a real opportunity to share views about a decision. I am asking what happened in your case, if anything; hypothetical plans are different from something you have actually done.'
            elif goal in {'problem_action','accountability','escalation'}:
                answer='I mean what you would expect to do if a service were operating and you noticed a problem. I do not have verified local complaint or escalation details for '+area+'.'
            elif goal=='ongoing_role':
                answer='I am asking whether residents should continue to have a role if a service becomes regular, and what that role might look like. This is about your view, not a claim that a service exists.'
            elif re.search(r'\b(?:how.*work|how.*operate)\b',current_question,re.I):
                answer='The approved description establishes that a drone is an aircraft that can fly without a pilot sitting inside it. I do not have verified technical details here about how a particular model is controlled or powered.'
            else:
                answer='You can answer from your experience, expectations or what you have heard. It is also fine to say that you are unsure or do not know.'
        if not answer:
            answer='I do not have verified information to answer that specific question. I can keep the point open and continue using what you know or would expect.'
        responses.append({'category':category,'text':answer,'source_passage_used':source_used,
                          'repeated_category':repeated})
    return responses


def v2_information_plan(text, result, city, corpus):
    """Resolve narrow sourcing exceptions for model-led question answering."""
    request = information_request_text(text)
    annotation = (result.get('interpretation') or {}).get('information_request_quote', '')
    # The source span is resolved by Python, but it does not alone establish
    # intent. Require a direct question or request within the screened answer.
    if annotation and annotation in text and direct_information_request(annotation):
        request = request or annotation
    if not request or not direct_information_request(request):
        return None
    local = bool(re.search(r'\b(?:my city|in our area|operate here|already operating|currently operating)\b', request, re.I)
                 or (city and re.search(r'\b'+re.escape(city)+r'\b', request, re.I)))
    if local and re.search(r'\b(?:deliver\w*|operat\w*|service|trials?|routes?|flights?)\b', request, re.I):
        return 'local_activity', None
    if re.search(r'\b(?:IAM.CC|Living Lab|the project)\b', request, re.I):
        from .chat_retrieval import search_iamcc_knowledge
        matches = search_iamcc_knowledge(corpus, request)['passages']
        if matches and len(matches[0].get('text', '')) <= 600:
            passage = dict(matches[0])
            passage['text'] = ('The registered project material describes the following in context. '
                               'It does not establish a current local operation. ' + passage['text'])
            return 'project_reference', passage
        return 'unverified_project_information', None
    answer = result.get('general_information', '')
    if (answer and annotation and annotation in text and direct_information_request(annotation)
            and not local and set(information_need_kinds(request)) <= {'clarify_current_question'}
            and not re.search(r'what do you mean|why are you asking|this question', request, re.I)
            and re.match(r'^(?:in general|generally|typically|it depends|for example)\b', answer, re.I)
            and not re.search(r'\b(?:CRL|ORL|TRL|SRL|IAM.CC|approved|authorised|authorized|'
                              r'currently operates|actual deployment|guarantees)\b|\d|https?://', answer, re.I)):
        return 'general_model_information', None
    return None
