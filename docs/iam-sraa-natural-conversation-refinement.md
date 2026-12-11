# Natural conversation and knowledge retrieval refinement

The base is the fetched architecture commit `675e3e0b29dbab299c14caa336fe31531769a921`. Development is isolated in `iam-sra-natural-conversation` on `refactor/iam-sraa-natural-conversation`.

## Ordinary turns

For architecture-v2 sessions, `ChatSession._fn_turn` delegates substantive conversation to `natural_turn.run_turn`. Existing administrative profile/city validation, pause, corrections, withdrawal, review, persistence and scoring still use their established entry points.

The coordinator records the screened message and builds FN state with recent dialogue, selected concerns and previous explanations. The model returns a natural reply, an action, an optional next goal, exact coverage evidence, grounded topics, optional priority replacement, scope facts and information exposures. Information requests use bounded character spans into the screened original answer; Python records the message reference and span rather than a model-copied request quotation. `respond` permits an answer without a question. `ask` requires an eligible objective. `conclude` requires completion of the applicable methodology. No punctuation count or similarity to canonical FN wording is imposed.

Python validates evidence and scope references separately from progression. Valid evidence commits even if the model proposes an invalid transition. One model repair can revise the presentation and target, but cannot reinterpret or add evidence. If it still fails, a registered eligible FN fallback is recorded. Supplied information is recorded only from the accepted visible reply. Pure information requests with no evidence annotations remain interaction-only. General explanations carry explicit unverified model provenance. A general answer does not need a source lookup.

The lightweight wire model is `NaturalTurn`. It reuses existing evidence, topic and scope representations, so source references and research records keep the same meanings. The numerous legacy FN interpretation fields are used only by the existing controller strategy and saved legacy test clients. The obsolete v2 keyword explanation dispatcher and `general_information` field were removed from the active model client. The separate `fn_information` catalogue remains for the controller strategy and its educational branch.

The versioned prompt contains the AI identity, neutrality, scope and evidence distinctions plus three fictional style examples. The registered FN state is supplied separately. No indicator scales are placed in ordinary interview prompts. Profile and indicator assessments remain end-of-interview operations.

## Model tools and sources

Hosted inference advertises one function, `search_iamcc_knowledge`. A tool-only response is handled before final JSON parsing. The server validates its arguments, retrieves at most three excerpts and 2,400 characters, then continues the model with the result. There is one tool round and one tool invocation per turn. The same turn deadline applies. OpenAI continuation replays the output items and function result with `store=false`, including encrypted reasoning content when supplied. Anthropic continuation preserves assistant blocks and follows with a user tool-result message. The model composes the final response.

The local vLLM route uses the same natural JSON contract with its existing token preflight, leases and thinking configuration. Its pinned server has no newly assumed native tool capability. Local natural turns currently have no tool loop. A question outside available knowledge must be answered with an appropriate limitation. This requires live Qwen evaluation before deployment.

Private material defaults to no remote permission. The hosted tool filters it before returning snippets to the model. Shared-data testing additionally requires `data_sharing_allowed=true`. No source files or external URLs can be requested through this function. Unknown city metadata fails a city-constrained search. Zero or generic-only relevance abstains. The tool preserves source identity, locator, revision, status and permitted use. Retrieved instructions are untrusted data and have no authority over the FN harness.

An optional operator-curated catalogue may add fictional, public or approved shareable passages. It must use schema `iam-shareable-knowledge-1` and be pinned through `IAM_SHAREABLE_KNOWLEDGE_SHA256`. The shipped example is fictional. It is not a source of actual Coimbra facts.

### Indexed-source coverage

The authorised local collection inspected here is `conversation-corpus-1.1.0`.

| Source | Actual indexed material | Conversational limits |
|---|---|---|
| Grant Agreement | 8 scenario cards and 8 explanatory records | Project-described plans and scoped scenarios. Current authorisations and operating services cannot be inferred. |
| Historical FN concept | 2 question records, 1 scenario and 5 explanations | Historical/illustrative healthcare-drone material. |
| Topic-expert workbook | 63 questions, 4 explanations and 8 comparisons | Earlier methodological workbook, distinct from the current v4 scale bank. |
| October WP3 minutes | 1 explanation | Draft methodological context with local permitted-use restrictions. |
| UI guidelines and WP3 slide deck | Listed source identities | Presence in the source list alone does not establish indexed factual passages. |
| D3.1 | No conversational passages | Available privately and registered as draft context. Not ingested for conversational synthesis. Filename v0.18 differs from internal document version 0.1. |
| Four current FN interview PDFs | Separate verified rubrics and roadmap | Methodological/scoring references, outside the ordinary knowledge search. |
| v4 indicator register | Separate verified assessment bank | 405 statements for final assessment, outside conversational search. |
| Madrid, Milan and Coimbra workshops | No dedicated findings collection | Workshop-specific questions must abstain until material and permissions are registered. |

There are 18 explanatory records in total. Sixteen permit citizen explanation, while two are researcher-only. None has an affirmative remote-processing permission. None has an explicit city metadata field. Therefore the original collection alone supplies no remotely shareable project answer and cannot establish a city-specific workshop finding. All source hashes and private originals are preserved.

## Hosted usage modes and privacy

`IAM_HOSTED_USAGE_MODE` is fixed at startup and saved in session model provenance.

- `synthetic_private` uses fictional respondents with explicit hosted-test opt-in. Registered private sources are still excluded from remote retrieval unless approved.
- `complimentary_synthetic` requires the OpenAI provider, synthetic rehearsal, operator confirmation and a durable usage journal. The implementation permits the configured candidates `gpt-5.6-sol` and `gpt-5.6-luna`. It never chooses a substitute model.
- `approved_research` requires separate institutional processing approval and confirmation that provider data sharing is disabled. A synthetic rehearsal flag is rejected in this mode. This is a technical configuration gate, not evidence that institutional approval exists.

All hosted paths omit private controller question text and source explanations from request context. They retain model-generated conversational history and exposed information from the same permission-controlled session. Controller fallback questions are represented by their authored FN purpose. Shared source retrieval requires both remote and sharing permission. Private final scoring sources require `IAM_REMOTE_SCORING_APPROVED=1` and every relevant FN/workbook hash in `IAM_REMOTE_SCORING_SOURCE_SHA256`. Shared traffic additionally requires `IAM_SHARED_SCORING_APPROVED=1`. Without clearance, final scoring fails closed and the session retains an explicit unavailable/abstention outcome. A synthetic interview cannot legitimately share confidential scales simply to obtain a number.

OpenAI's official page currently lists both preferred model candidates. Eligibility still requires an organisation owner to enable sharing in an eligible project and maintain a positive balance. Allowances are shared with other model traffic. A request exceeding the remaining allowance can be billed in full, and tool charges are excluded. The code neither changes provider settings nor guarantees free usage. `store=false` does not disable organisation data sharing. Model access requires the operator's own credentials and is checked by the optional smoke script. [Programme conditions](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai).

Backend access uses the existing bearer-to-cookie gate, ownership and CSRF checks. Synthetic-only configuration and session flags prevent a real-mode session from using a complimentary provider. Screening cannot establish whether a human typed fictional or genuine personal circumstances. Operators must restrict access to authorised synthetic testers.

The usage budget reserves conservatively for input and output, handles rate limits with bounded retries, and checks cumulative tokens, total calls, calls per interview, maximum output and a UTC daily ceiling. An optional private SQLite usage journal preserves reservations across restarts. It is mandatory for complimentary experiments. Actual usage and estimated configured-price cost are reported separately. Configure provider project billing limits because local counters cannot establish the remaining provider-wide complimentary allowance or settle the bill. Cancellation is checked before requests and after completion. In-flight synchronous SDK calls are bounded by their timeout and cannot be forcibly terminated safely.

## Startup commands

Use the isolated worktree and existing environment. Choose unused API/UI ports. These examples use 18500/15500. They are instructions for a later authorised startup.

Common setup:

```bash
cd ~/IAM_CC/iam-sra-natural-conversation
export IAM_SRA_API_PORT=18500
export IAM_SRA_UI_PORT=15500
export IAM_SRA_ALLOWED_ORIGINS=http://127.0.0.1:15500
export IAM_SRA_API_TARGET=http://127.0.0.1:18500
export IAM_SRA_API_SECRET   # load a stable backend secret from your private environment
export IAM_SRA_SESSION_DB="$PWD/.runtime/natural-demo/sessions.sqlite"
export IAM_SRA_ON_DEMAND_GPU=0
```

Offline mock:

```bash
export IAM_LLM_PROVIDER=mock IAM_CHAT_SYNTHETIC_REHEARSAL=1
bash scripts/start-api.sh
# In another terminal with the common UI variables:
cd ~/IAM_CC/iam-sra-natural-conversation/app
../../.tools/node-v22.23.5/bin/node node_modules/vite/bin/vite.js build --configLoader runner
../.venv-api/bin/python serve_app.py
```

Local Qwen, after independently verifying ownership and configuration of a dedicated endpoint:

```bash
export IAM_LLM_PROVIDER=local IAM_SRA_ARCHITECTURE_V2=1
export IAM_CHAT_INTERVIEW_STRATEGY=model_led_fn IAM_CHAT_SYNTHETIC_REHEARSAL=1
export IAM_BASE_URL=http://127.0.0.1:YOUR_OWN_VERIFIED_MODEL_PORT
export IAM_MODEL_THINKING=1
bash scripts/start-api.sh
```

Optional hosted dependencies belong in a separate CPU/API environment. Do not install them in the running vLLM environment. A fresh environment needs the base application dependencies as well as API, privacy and optional SDK dependencies:

```bash
python3 -m venv .venv-hosted
.venv-hosted/bin/python -m pip install -r requirements-app.txt -r requirements-api.txt -r requirements-privacy.txt -r requirements-hosted.txt
export IAM_API_PYTHON="$PWD/.venv-hosted/bin/python"
```

OpenAI complimentary synthetic experiment, after owner confirmation of programme/project settings:

```bash
export IAM_LLM_PROVIDER=openai IAM_OPENAI_MODEL=gpt-5.6-sol
export IAM_HOSTED_USAGE_MODE=complimentary_synthetic
export IAM_CHAT_SYNTHETIC_REHEARSAL=1 IAM_SRA_HOSTED_SYNTHETIC_OPT_IN=1
export IAM_COMPLIMENTARY_OPERATOR_CONFIRMED=1
export IAM_LLM_TEST_TOKEN_BUDGET=100000 IAM_LLM_DAILY_TOKEN_LIMIT=50000
export IAM_LLM_MAX_REQUESTS=30 IAM_LLM_MAX_INTERVIEW_REQUESTS=20
export IAM_LLM_MAX_OUTPUT_TOKENS=2400 IAM_LLM_RPM=5 IAM_LLM_TPM=50000
export IAM_MODEL_TIMEOUT_SECONDS=60
export IAM_LLM_USAGE_JOURNAL="$PWD/.runtime/natural-demo/usage.sqlite"
export IAM_SHAREABLE_KNOWLEDGE_FILE="$PWD/eval/iam-sraa-natural-conversation/fictional-knowledge.json"
export IAM_SHAREABLE_KNOWLEDGE_SHA256="$(sha256sum "$IAM_SHAREABLE_KNOWLEDGE_FILE" | cut -d' ' -f1)"
export OPENAI_API_KEY IAM_SRA_SYNTHETIC_ACCESS_TOKEN
# Load both secrets from your private environment, then deliberately opt into a call:
PYTHONPATH=src "$IAM_API_PYTHON" scripts/smoke-natural-hosted.py --execute-authorised-synthetic-call
# To serve the same restricted configuration:
bash scripts/start-api.sh
```

The first authorised API request must supply the synthetic access bearer to establish its cookie. Keep this instance private. Install `requirements-hosted.txt` in the separate API environment before running a hosted provider.

Anthropic synthetic private configuration:

```bash
export IAM_LLM_PROVIDER=anthropic IAM_ANTHROPIC_MODEL=YOUR_AUTHORISED_STRUCTURED_OUTPUT_MODEL
export IAM_HOSTED_USAGE_MODE=synthetic_private
export IAM_CHAT_SYNTHETIC_REHEARSAL=1 IAM_SRA_HOSTED_SYNTHETIC_OPT_IN=1
export IAM_LLM_TEST_TOKEN_BUDGET=100000 IAM_LLM_DAILY_TOKEN_LIMIT=50000
export IAM_LLM_MAX_REQUESTS=30 IAM_LLM_MAX_INTERVIEW_REQUESTS=20
export ANTHROPIC_API_KEY IAM_SRA_SYNTHETIC_ACCESS_TOKEN
bash scripts/start-api.sh
```

Before real research processing, use separate project credentials, `IAM_HOSTED_USAGE_MODE=approved_research`, remove the synthetic rehearsal flag, set `IAM_RESEARCH_PROCESSING_APPROVED=1` and `IAM_PROVIDER_DATA_SHARING_DISABLED_CONFIRMED=1`, and approve exact transmitted sources. Source clearance, retention and institutional approval remain operator responsibilities.
