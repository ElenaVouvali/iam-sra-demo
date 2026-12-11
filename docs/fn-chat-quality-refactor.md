# FN conversational core refactor

This isolated refinement is based on `adf2b6e46f749a12b37bdab5f723f805af5fa910`.
It does not alter registered FN references, readiness scales, privacy screening,
scoring rules, GPU configuration, or any running review service.

## Audited request path

`ChatSession._fn_turn()` builds the state/evidence snapshot and calls
`ChatSession._request()`, which selects the latest screened respondent answer,
attaches bounded prior exchanges, retrieves optional source context, and calls
`ChatClient.turn()`. The client sends a structured request through
`ConversationClient` and `LLMTransport` to the configured vLLM/Qwen endpoint.
`validate_reply()` validates exact evidence references and independently checks
the proposed model-led plan and wording. `ChatSession._model_led_route()` then
validates objective eligibility and completion before showing the next question.
`FNInterview.snapshot()` excludes covered, inapplicable and already asked goals
from the eligible set; the model may choose among the remaining goals rather
than follow a first-uncovered scheduler.

The audit found these specific risks:

* The model-led system prompt was assembled using chained `.replace()` calls.
  One replacement targeted a sentence absent from the source prompt, so its
  intended instruction silently had no effect. The shared prompt also told the
  controller-led strategy that Python supplied canonical questions, while the
  model-led variant depended on replacing just that sentence.
* `ChatClient.turn()` first built a long generic prompt and immediately
  overwrote it for FN interpretation. That duplicated contradictory prompt
  logic in source and made it difficult to see the actual prompt sent.
* Invalid next-question wording is checked after answer interpretation. The
  validator records plan rejection separately, and the session can retain the
  grounded interpretation while choosing a safe fallback; this separation is
  preserved. Some fallback paths still use registered canonical wording, so a
  poorly contextualized proposal can sound repetitive even though evidence is
  retained.
* Information-request classification, category selection, repeat suppression,
  source selection, exposure provenance and session mutation were all inside a
  single long `ChatSession` method. That made it difficult to test natural
  request-vs-condition distinctions independently.
* Lexical chat retrieval returned top-ranked passages even when every passage
  had a zero score. This could put unrelated text into the prompt. The shared
  legacy ranker remains unchanged; the chat-only adapter now abstains on those
  results.

## Changes

`chat_client.py` now has one explicit shared FN interpretation prompt, with
separate controller-led and model-led strategy instructions and explicit
prompt-version identifiers. It states the boundary clearly: Qwen interprets
and, for model-led FN, proposes an eligible next objective/question; Python
owns state, evidence, applicability, transition validation, completion,
privacy and scoring. Ordinary interview turns are not asked to calculate
readiness scores. The existing structured-output schema is unchanged.

Information classification and bounded explanation choice now live in
`fn_information.py` as pure helpers. `ChatSession` remains the sole owner of
exposure, message and routing-state mutations. The existing public session and
export fields are preserved, including source identity, request evidence links,
and `prior_knowledge=False` for supplied information. Legacy helper imports
from `adaptive_interview.py` continue to work.

Chat retrieval now filters only its own ranked output to passages with positive
lexical relevance. The retrieval query uses a recognized information-request
span when present, avoiding dilution by unrelated clauses in a mixed response.
Source allowlists, identities, permitted use, private corpus integrity checks
and retrieval bounds remain in force.

## Limits

The explanation catalogue remains bounded and authored/source-grounded; it is
not a general factual answer engine. Open-ended facts that are not established
by registered sources receive an explicit limitation. No live model or GPU
evaluation is performed in this branch task. The isolated automated checks
must be interpreted as software-contract tests, not evidence of conversational
quality on Qwen.
