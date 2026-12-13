# Observable IAM-SRAA conversational assistant

This is an isolated development iteration, not an FN-approved assessment release.
Base: `249ec3865771c7b004b259189f1d8f743f7ad4ae`.
Branch: `feat/iam-sraa-observable-assistant`.
Worktree: `/home/elvouvali/IAM_CC/iam-sra-observable-assistant`.
No hosted inference, GPU interview, public deployment or push was performed.

## Runtime and observed defects

The active architecture-v2 path is `ChatSession.send` → `_send`/`_fn_turn`
→ `natural_turn.run_turn` → `ConversationClient.natural_turn` → provider
→ structured validation → optional repair/verifier → session commit.
The earlier `_trace` reconstructed decisions from legacy `_last_decision` fields.
The natural path did not reliably populate them: zero calls or accepted wording
could appear even when neither had been measured. Instrumentation was committed
and the unchanged baseline tests rerun before conversational modifications.

Other reproduced defects were clarification text entering the evidence pool,
repaired mixed answers losing their substantive status, follow-up counts not
including natural questions, older priority originals missing from hosted
context, and the latest assistant explanation replacing the unanswered question.
The real browser also found that the static proxy removed Authorization headers;
API unit tests alone could not reveal that login failure.

Ordinary execution now screens and records the original, supplies bounded
context with explicit included/omitted originals, lets the model answer and
propose progression, resolves at most one optional knowledge lookup, validates
references and transition, selectively verifies critical claims, and commits
accepted state and visible response. One ordinary turn normally uses one model
call; a tool continuation, bounded repair or critical verification adds calls.
Tracing itself adds no model calls. All originals stay server-side; final scoring
continues using the existing evidence/budget path rather than this history slice.

## Contract and memory

`fn-natural-turn-2.0.0` retains the compact flat v1 fields: `reply`, `action`,
`next_goal_id`, `coverage`, `topics`, `priorities`, `context_facts`,
`information_exposures`, and organisational scope disposition. It adds:

| Field | Meaning and destination |
| --- | --- |
| `message_intent` | interaction_only/substantive/mixed; pure interaction stays in transcript, outside readiness evidence |
| clarify/rephrase action | preserve the pending objective; rephrase changes its displayed wording |
| coverage `evidence_kind` | negative/hypothetical/normative/knowledge/action/influence/uncertain/declined interpretation, not a level |
| exposure `request_span` | Unicode offsets resolved against screened original |
| exposure `claim_scope` | general/project/local, with source checks |
| pending question | original/display ID, objective, accepted text, answered state |

Old wire producers remain usable through optional defaults. Research
`evidence_references[].interpretations` stores accepted goal annotations; the
versioned schema was updated. Persisted sessions restore missing optional fields
with defaults. Private controller wording is not transmitted without clearance:
a permitted purpose is explicitly labelled as purpose-only context instead.
A repair cannot overwrite accepted coverage, scope, concerns or priorities.
Interaction status uses the original committed interpretation, not emptied repair
fields. Explicit pending identity survives explanation, pause and refresh.

The prompt remains a single human-readable file, with untrusted participant and
retrieval content distinguished from policy. No ordinary-turn score is requested.
Canonical onboarding/control, correction, review and legacy comparison paths are
retained for compatibility; this is not a wholesale replacement of ChatSession.
The optional post-review learning offer is a mode boundary, not a new educational
platform. No learning conversation or automatic higher score is claimed.

## Developer execution records

`execution_trace.py` uses a context-local recorder attached to the existing
session. Version: `iam-sra-chat-decision-trace-2.0.0`. It records actual input,
route, context, prompt, provider, retrieval, interpretation, validation, repair,
verification, state, reply and assessment events at their execution boundaries.
Events distinguish failed/unavailable/skipped/not_run from passed. Counters at
call boundaries include failed calls, HTTP attempts, retrieval, repair,
verification, scoring, reservations and provider-reported tokens when returned.
UTC and monotonic offsets permit wall-time interpretation without summing
possibly overlapping work. Provider and resolved model/response ID are distinct;
unknown values remain unknown. Installed SDK version is recorded when available.
Code commit/dirty status, prompt/hash, actual schemas and source metadata are
observable artifacts, not explanations of the model's hidden reasoning.

Full capture requires all of: synthetic session, development environment, enabled
trace, strong separate developer token and `full_synthetic` detail. Metadata mode
does not capture content. Every content artifact is screened; unsafe or oversized
artifacts are withheld with status. Reasoning/thinking blocks, credentials and
headers are excluded. Opaque provider continuation blocks remain transient only.
Default retention: 120 turns and approximately 8MB per session, bounded maxima;
eviction is explicit. Session expiry/withdrawal/deletion removes session-owned
records. Owner-scoped API-attempt metadata is bounded to 32 entries and is not
persisted across restart. Unowned authentication failures cannot be associated
with a participant session. No raw rejected input is retained.

`/dev/chat` uses the same chat and authorised browser owner. Its separate bearer
authorises inspector access, but cannot create participant ownership. Both gates
are enforced on the API, with CSRF on mutation and no-store responses. Tokens are
memory-only password inputs, never URL parameters or localStorage. Notes have an
explicit category, expected behaviour and idempotent request ID; they are screened
and stored outside evidence. Saving notes refreshes the session version before
submitting further answers. Participant and ordinary research exports omit traces.

The inspector offers turn selection, event details, JSON/Markdown exports, flags
and deterministic replay. Replay revalidates captured references/schema/transition
only: zero network, no semantic rejudgment, no source-session mutation. Full
transport replay and independent causal diagnosis are not implemented. Missing
or withheld artifacts produce unavailable, not invented success. Fault category
starts unknown; a reviewer must justify a more specific label from events.

## Verification and scientific boundaries

`semantic_verification.py` separates source membership and exact quotes from
semantic support. Critical is the default for actual hosted adapters; off is
explicit diagnostic/local mode, audit_all is synthetic-only. One bounded batched
request checks high-impact activity/influence/scope/conclusion and source-backed
project/local claims against exact originals and authorised excerpts. General
explanations and harmless clarification need no verifier request. No source for a
project/local assertion, or city-neutral material for a local fact, fails closed.
Structured verdicts are supported/contradicted/insufficient with short rationales.
Unsupported critical annotations become unresolved while original testimony and
unaffected annotations survive. Verifier failure cannot establish support.

A bounded audit also checks evidence-bearing profile/indicator decisions. Failure
suppresses numerical fallback instead of manufacturing a score. The official
nine-anchor comparator, 15 indicator records, scope, corrections, abstention,
participant review and aggregation restrictions remain. Stage considered is not
capability demonstrated; unresolved disposition is not positive score evidence.
The verifier may share the interviewing model and is explicitly a dependent
judgment. Mock tests establish control flow, not correctness of its semantics.

## Sources and retrieval

Permission-aware lexical BM25 remains the default. The model may request one
lookup plus continuation; no mandatory lookup or web fallback was added.
Trusted session city/profile constrain retrieval; a different city is allowed
only when explicitly mentioned in the original question. This mention check is
not semantic proof. The verifier also sees the original request. Generic overlap
alone no longer answers an unrelated specific topic. Conflicting city passages
are excluded; city-neutral background is labelled and cannot verify local facts.
Results distinguish retrieved, only_general_background, no_relevant_source,
no_authorised_source (existing spelling retained), invalid_arguments and
unavailable. Filter/rank events expose denied IDs/reasons locally, not denied text
to the provider. Source IDs must be unique across registered collections.

The local inventory found 26 files, 17 with exact registered hashes. Registered
copies include all four FN examples, v4 workbook/bank, GA.pdf and the UI guide.
D3.1 v0.4 PDF, Madrid workshop and city interview conclusions exist but their
actual bytes did not match a registered source entry in this inventory. The older
D3.1 DOCX is registered. File presence or hash registration is not permission or
approval. Revision/date remains unknown where not registered. No standalone
approved Milan/Coimbra collection was established. No private contents were
opened for this coding session; hashes and metadata only were inventoried.

Existing local corpus baseline: 18 explanation records, 16 citizen-explanation
permitted, no explicitly remote-enabled records. It does not become an expanded
approved project corpus automatically. `scripts/iamcc-knowledge.py` provides local
inventory, hash-checked manifest build and configured-catalogue validation.
PDF page/paragraph chunks are bounded to 250 words. Methodology stays outside
ordinary RAG. Builds default to unreviewed, researcher-only, remote=false,
sharing=false. Operators must review every extraction, locator and permission.
No documents were uploaded, new approvals inferred or embedding model downloaded.

The committed fixture collection is explicitly fictional, six records including
a permission-denied sentinel. The 36 manually authored EN/ES/IT/PT qrels include
baseline and holdout cases. Real-detector benchmark: recall@3 and MRR 0.6364,
abstention precision 0.6000, recall 0.8571, wall time 10.79s. These are small
fictional retrieval measurements, not real project answer accuracy. Some
multilingual queries were rejected by privacy screening, explicitly reported;
English-only screening and lexical cross-language limits remain. A relevant dated
plan still does not establish current operation. No hybrid improvement claimed.
The smallest next retrieval improvement is human review of these misses and
approved multilingual source metadata before selecting an embedding dependency.

## Tests and honest evaluation

Baseline five suites: 51 passed. Same suites after instrumentation: 51 passed.
Final five plus 19 new observable tests: 70 passed, one dependency warning.
Dedicated real Presidio tests run alongside explicitly synthetic detector tests.

Broader identical selection at base: 612 passed, 34 failed. Refined selection plus
19 new tests: 632 passed, 33 failed. Failure-name comparison found no new failure;
one resource-sensitive real-privacy test passed only in the latter run. The
remaining 33 failures are inherited (older scoring/review expectations, privacy
resource/API cases and lifecycle fixtures); they were not weakened. Therefore this
is not an all-green release. Full reruns can vary with real resource availability.

Exact focused command:

```bash
PYTHONPATH=src .venv-api/bin/python -m pytest -q \
 tests/test_natural_conversation.py tests/test_iam_sraa_refinement.py \
 tests/test_architecture_interviews.py tests/test_architecture_providers.py \
 tests/test_architecture_records.py tests/test_observable_assistant.py
```

The broader command additionally selects test_fn_model_led.py,
test_fn_interpretation.py, test_fn_adaptive_repairs.py, test_chat_retrieval.py,
test_chat_conversation.py, test_api_integration.py, test_fn_interview.py,
test_fn_thinking.py, test_model_lifecycle.py, test_privacy.py,
test_indicator_assessment.py, test_readiness_score.py and
test_import_readiness_scales.py, all under tests/.

Vue direct Node suite: 22 passed. Production build passed. Existing actual-browser
architecture walkthrough passed completion, review, feedback, export and 15
research records with mock inference. New Firefox walkthrough passed actual API
and proxy access bootstrap, Enter/free text, explanation, clarification,
pause/resume, refresh without duplicate answers, authenticated inspector,
flagging, offline replay, safe exports and true desktop/mobile viewports.
Firefox's unsupported orientation command was avoided using its supported BiDi
viewport operation. No browser runtime errors remained in the final run.
No accessibility certification, all-browser coverage or unscripted hosted
conversation is claimed. Retry/correction and privacy invariants also have
backend coverage; they were not all exercised through this new browser walk.

```bash
cd app
../../.tools/node-v22.23.5/bin/node --experimental-vm-modules tests/chat_conversation.test.mjs
../../.tools/node-v22.23.5/bin/node node_modules/vite/bin/vite.js build --configLoader runner
cd ..
PYTHONPATH=src .venv-api/bin/python scripts/test-fn-architecture-browser.py --node ../.tools/node-v22.23.5/bin/node
PYTHONPATH=src .venv-api/bin/python scripts/test-observable-browser.py
PYTHONPATH=src .venv-api/bin/python scripts/eval-observable-retrieval.py
```

Private examples/screenshots: `.runtime/browser-observable/trace.json`, `trace.md`,
`participant-desktop.png`, `participant-mobile.png`, `inspector-desktop.png`,
`inspector-mobile.png`. These are actual built-app screenshots and screened
session exports, not mockups. They can contain assembled private FN wording and
are deliberately not committed or embedded here. Inventory and benchmark are
`.runtime/source-inventory.json` and `.runtime/retrieval-evaluation.json`.

Hosted SDKs/credentials/model access, actual source-egress approvals and account
billing/eligibility have not been established. No real OpenAI/Anthropic quality,
latency or cost result exists for this iteration. No GPU service was changed.
See the launch guide for explicit operator-run synthetic testing. This branch is
ready for isolated mock debugging and permission-gated synthetic hosted discovery,
not unsupervised participants, official scoring validation or public release.

## Reproducible review protocol

`eval/observable-assistant/evidence-cases.jsonl` adds 14 contrastive, explicitly
fictional baseline/holdout review probes across profiles. These are desired
interpretations, not keyword scoring rules or validated readiness labels.
Use them for later blinded human review of captured actual replies/annotations.
For each turn rate relevance, neutrality, question context, repetition, evidence
precision, source entailment, temporal/city/object scope and uncertainty as
acceptable/needs correction/unassessable. Cite the exact event and original words
for each defect. Score correctness requires an authorised methodological reviewer;
a short rationale from the same verifier model is not independent validation.
Never derive a numeric readiness level from these fixture labels.

`scripts/eval-observable-traces.py TRACE_JSON` checks monotonic event ordering,
per-turn counter totals and offline reference replay, and reports calls and wall
time. It ran successfully on the actual private browser export. This checks trace
accounting only; human review and a real hosted run are still required.
The final retrieval rerun also reported exact-source coverage0.6364, zero
conflicting-city returns and zero local requests answered with general-only
background in this dataset. Eight cases were privacy-rejected. That bounded
result is not a universal city-safety or multilingual guarantee.
