# Natural conversation refinement: executed evaluation

This is an offline engineering evaluation, not Future Needs approval or a measurement of GPT/Claude conversational quality. No paid inference, real OpenAI/Anthropic call, live Qwen interview or deployment change was executed.

## Reproducible starting point

Base: `675e3e0b29dbab299c14caa336fe31531769a921`, fetched from `feat/iam-sraa-model-led-architecture`. Worktree: `~/IAM_CC/iam-sra-natural-conversation`; branch: `refactor/iam-sraa-natural-conversation`. Existing review checkouts and GPU services were left untouched.

The original three architecture suites passed **26 tests** before editing. A second baseline used `git archive` of that exact commit under `/tmp/iam-natural-base`, with the existing authorised private reference collection linked read-only by convention. The selected broad baseline produced **587 passed, 34 failed**, including a privacy-resource/API failure that did not reproduce consistently. The selected tests have their actual private references here; public CI still cannot reproduce private-source checks without authorised references.

## Commands

Run from the isolated worktree with its linked existing `.venv-api` environment:

```bash
PYTHONPATH=src .venv-api/bin/python -m pytest -q \
 tests/test_architecture_interviews.py tests/test_architecture_records.py \
 tests/test_architecture_providers.py tests/test_natural_conversation.py

PYTHONPATH=src .venv-api/bin/python -m pytest -q \
 tests/test_fn_model_led.py tests/test_fn_interpretation.py \
 tests/test_fn_adaptive_repairs.py tests/test_chat_retrieval.py \
 tests/test_chat_conversation.py tests/test_api_integration.py \
 tests/test_fn_interview.py tests/test_fn_thinking.py \
 tests/test_model_lifecycle.py tests/test_privacy.py \
 tests/test_indicator_assessment.py tests/test_readiness_score.py \
 tests/test_import_readiness_scales.py tests/test_architecture_providers.py \
 tests/test_architecture_interviews.py tests/test_architecture_records.py \
 tests/test_natural_conversation.py

.venv-api/bin/python -m compileall -q src/iam_sra scripts/smoke-natural-hosted.py
git diff --check
```

Frontend uses the available project-local Node 22:

```bash
cd app
../../.tools/node-v22.23.5/bin/node --experimental-vm-modules --test tests/chat_conversation.test.mjs
../../.tools/node-v22.23.5/bin/node node_modules/vite/bin/vite.js build --configLoader runner
cd ..
PYTHONPATH=src .venv-api/bin/python scripts/test-fn-architecture-browser.py \
 --node ../.tools/node-v22.23.5/bin/node
```

The browser command needs permission to bind temporary loopback ports. It runs its own temporary API/database/frontend and closes those services. It does not attach to an existing review deployment or GPU.

The obsolete test of the removed v2 canned-information helper was replaced with tests of the actual natural-turn entry point. Frontend assertions were intentionally updated to require the composer beside choices. The existing FN, scoring, privacy and legacy routing assertions were otherwise retained.

## What the deterministic scenarios establish

| Scenario | Executed assertion | Model/tool calls |
|---|---|---|
| Unexpected general question | Qualified model reply survives unchanged; no mandatory retrieval; repeated questions can be answered again | 1 generation, 0 retrievals |
| Project-specific question | Both mocked SDKs issue a function/tool call, receive only an authorised fictional source and compose a final reply | 2 generations, 1 retrieval |
| Mixed concern and question | Noise evidence and an accountability answer coexist in one assistant message | 1 generation |
| Change of priorities | Explicit replacement updates the priority ledger without losing broader concerns | Scripted turns |
| Evidence reuse | Exact quotations can cover multiple applicable objectives | 1 generation in the targeted case |
| Invalid target | Original valid coverage survives; one correction chooses a permissible transition | 2 generations; 1 rejection |
| Natural wording | An eligible objective need not resemble a canonical question or end in exactly one question mark | 1 generation |
| Correction | Superseded evidence cannot support later coverage | Scripted turns |
| Unknown project facts | No authorised source yields uncertainty; no local service is invented by the scripted response | 1 bounded retrieval when requested |
| Malicious reference text | Source instructions remain data; the scripted response cannot add a score or override the evidence contract | Scripted tool continuation |
| Synthetic sharing | Private snippets and controller reference wording do not enter hosted prompts; real-mode sessions are rejected; private scoring needs separate permission | 0 SDK calls on rejected paths |
| Full interviews | Citizen short/extended, organisational and technical flows reach assessment, review and export with 15 internal indicator records | See measured fixture counts below |

Tests also exercise cancellation, 429 handling, no paid-model fallback, daily and per-interview budgets, restart-safe usage reservations, invalid citation/source IDs, source hashes and permissions, scope outside organisational remit, privacy in continuation history, and structural research-reference IDs without exempting respondent words.

Most software tests use the repository's declared synthetic privacy detector. Separate `presidio_live` tests and the actual browser use the installed real detector. Mocked SDK objects test wire protocols; they do not prove compatibility with a live account's model access or quota. An attempted standalone golden-flow replay with real privacy screening did not satisfy its mocked scoring-call assertion; it is not counted as a real-model or full real-privacy four-profile success.

## Four-flow fixture measurements

The existing exhaustive golden fixtures were executed through real conversation/scoring clients with a scripted provider and the declared synthetic detector. They intentionally traverse many registered objectives; these are not adaptive human interviews or evidence that interview length improved.

| Fixture | Respondent messages, including onboarding/review | Ordinary generation calls | Rejected transitions | Canonical transition fallbacks | Profile outcome | Internal indicator records |
|---|---:|---:|---:|---:|---|---:|
| Citizen short | 33 | 27 | 0 | 0 | Scripted supported suggestion | 15 |
| Citizen extended | 44 | 38 | 0 | 0 | Scripted supported suggestion | 15 |
| Organisation | 40 | 37 | 1 | 0 | Deliberate evidence-insufficient abstention | 15 |
| Technology | 38 | 35 | 3 | 0 | Deliberate evidence-insufficient abstention | 15 |

Each flow invoked one profile comparison and five bounded indicator batches. All indicator fixtures deliberately remained unassessed; none became Level 1. Citizen disagreements preserved the original result and recorded additional evidence. Aggregation eligibility remained false. These numbers include neither a real synthetic respondent model nor a validated semantic score. Generation token usage and warm-provider latency are unavailable from these zero-network scripts. The short fixture is not a demonstration of a shorter interview.

The existing 1/5/10/50-session persistence and isolation tests are included in the architecture-record suite. They test mock-provider concurrency, ownership, idempotency, interruption recovery and durable restart, not actual hosted RPM/TPM availability.

## Browser and privacy findings

The actual built Vue application was exercised using headless Firefox, the temporary API and a mock interviewer. The walkthrough includes natural-language onboarding, a drone explanation request, pause/resume, authorised refresh without duplicate answers, completion, final review, optional feedback and participant JSON download. Component tests additionally verify free text when predefined choices exist. Mock scoring can safely abstain; the walkthrough is not a real-model numerical-scoring test.

This walkthrough exposed missing structural paths for controller-generated `m<N>` evidence IDs in provider request envelopes and research records. Provider screening now preserves the existing semantic `user` envelope and screens continuation content independently of opaque SDK transport fields. Research screening recognises only bounded generated IDs in the specific profile, coverage, citation and metric reference fields. Quotes, feedback, arbitrary identifiers and genuine PII remain screened. No recogniser was disabled, no PERSON class was exempted, and no rejected content was exported.

## Results and inherited failures

Verification outcomes (the final source-span and wording-recovery contracts are covered by the focused suite and browser rerun):

| Check | Result |
|---|---|
| Focused architecture/provider/natural-turn acceptance | **47 passed** |
| Broad regression selection, before the final source-span and wording-recovery changes | **607 passed, 33 failed** |
| Same broad selection at the archived base, excluding new tests | **587 passed, 34 failed** |
| Vue chat component suite | **22 passed** |
| Production frontend build | **Passed** |
| Actual Firefox/UI/API walkthrough with mock inference | **Passed**, including participant JSON and privacy-screened research record |
| Compilation and whitespace checks | **Passed** |
| Real OpenAI/Anthropic calls | **Not executed** |
| Live A2/V100S interviews | **Not executed** |

Every final broad-suite failure name also appears in the base run. The one baseline-only failure was `test_api_real_privacy_resources_context_preview`; its disappearance is not claimed as a semantic improvement. During development, one new structural-privacy test incorrectly assumed the default synthetic detector tagged an opaque ID as a person. It was corrected to use an explicit recogniser double that reproduces that false positive and still rejects prose and genuine PII. The final targeted and broad runs pass that test.

[Machine-readable comparison counts and fixture measurements](../eval/iam-sraa-natural-conversation/evaluation-results.json) retain the comparison and four-flow measurements. Local detailed logs are `/tmp/iam-natural-base-regression.log`, `/tmp/iam-natural-final-regression.log`, `/tmp/iam-natural-final-acceptance.log`, `/tmp/iam-natural-span-browser.log`, `/tmp/iam-natural-vue.log` and `/tmp/iam-natural-build.log`. They are temporary local diagnostics, not required deployment inputs or published participant transcripts. The broad suite is intentionally reported even when old assertions fail. Existing failures primarily concern historical final-result wording/review choices, canonical question expectations, old uncertainty-routing expectations and lifecycle recovery wording. They were not loosened to make this refactor pass. A real-detector meeting-case export check also failed on one broad run and passed when rerun independently on both base and refined code; this nondeterminism remains a privacy reliability limitation.

## Source and live-processing limits

The source-coverage audit is in [the refinement/operator document](iam-sraa-natural-conversation-refinement.md). The original corpus has no explicitly remote-authorised explanations and no dedicated Living Lab workshop findings. D3.1 and the current FN/indicator scales are separate methodological references, not automatically available for conversational RAG. No private collection was uploaded or rebuilt.

No API credentials or installed hosted SDKs were available. Official documentation lists the preferred complimentary-model candidates, but organisation eligibility, owner opt-in, balance, model access and allowance remain unverified. Local limits cannot guarantee free use. The optional smoke script requires explicit execution authorisation and fictional inputs; it was not run.

Before an FN demonstration: resolve or explicitly accept the inherited regression backlog; install the optional hosted SDK in an isolated environment; obtain the required synthetic-testing and source permissions; configure a dedicated restricted project with billing limits; execute the bounded synthetic smoke; then evaluate naturalness, tool grounding, scoring and latency on real complete synthetic interviews. For a real-participant pilot, institutional processing approval and separate non-sharing credentials are also required. Local Qwen uses the new wire contract but has not been live-tested and has no newly implemented native retrieval-tool loop.


## Local commits and changed files

- `cfa1a1e`: compact natural reply contract and model-accessible knowledge continuation.
- `71b76b5`: free-text composer with choices, explicit synthetic smoke and bounded configuration.
- `57bd101`: scope preservation, hosted egress restrictions and structural privacy handling.
- `9c41c33`: source-bound request spans and preservation of evidence during invalid-wording repair.

The documentation/results commit follows these implementation commits. No push, merge, review-service restart or redeployment was performed.

Changed files by responsibility:

- Ordinary conversation: `src/iam_sra/natural_turn.py` (new), `chat_session.py`, `chat_client.py`, `conversation_client.py`, `fn_information.py`, and `prompts/fn-interviewer-v2.txt`.
- Knowledge and providers: `src/iam_sra/knowledge_tool.py` (new), `inference.py`, `mock_interviewer.py`, `api/adapter.py`, `api/__init__.py`, `privacy.py`, `scripts/start-api.sh`, and `scripts/smoke-natural-hosted.py` (new).
- Frontend: `app/src/components/ChatConversation.vue` and `app/tests/chat_conversation.test.mjs`.
- Tests: `tests/natural_fixture.py` (new), `test_natural_conversation.py` (new), `test_architecture_interviews.py`, `test_architecture_providers.py`, and `test_architecture_records.py`.
- Safe fictional artifacts: `eval/iam-sraa-natural-conversation/fictional-knowledge.json` and `evaluation-results.json`.
- Reports: this document and `docs/iam-sraa-natural-conversation-refinement.md`.

No registered FN source, scoring scale, profile scoring module, indicator-assessment module, database schema or aggregation policy was modified. No file was retired wholesale. The removed code was the superseded v2 canned-information dispatcher, redundant legacy-v2 model fields and an unused import. Legacy structured contracts remain only for the supported controller strategy and compatibility callers.
