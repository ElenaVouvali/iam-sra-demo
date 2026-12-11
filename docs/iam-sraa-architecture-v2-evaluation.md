# IAM-SRAA v2 evaluation

The branch was based on the fetched GitHub commit `b907e3dfed585f9ddb96ab3df4363ee1d291c45c`. Tests ran in the isolated Liono worktree using the existing Python environment, locally registered private sources and Node 22. Tests with scripted model output validate application behaviour. They cannot establish participant experience or expert agreement with a readiness judgment.

## Baseline and regressions

The initial six-suite baseline returned **325 passed, 5 failed**. The broader regression run returned **562 passed, 33 failed**. The same 33 test names were reproduced on the base commit in two baseline groups. The extra three-suite baseline returned **114 passed, 28 failed**. Failures group into 25 FN interview tests, four FN interpretation tests, two thinking tests, one adaptive repair and one model lifecycle test. They cover pre-existing onboarding, routing, review display and recovery expectations. Their assertions remain in place. The regression suite therefore remains red as a release gate.

```bash
PYTHONPATH=src .venv-api/bin/python -m pytest -q \
  tests/test_fn_model_led.py tests/test_fn_interpretation.py \
  tests/test_fn_adaptive_repairs.py tests/test_chat_retrieval.py \
  tests/test_chat_conversation.py tests/test_api_integration.py \
  tests/test_fn_interview.py tests/test_fn_thinking.py \
  tests/test_model_lifecycle.py tests/test_privacy.py \
  tests/test_indicator_assessment.py tests/test_readiness_score.py \
  tests/test_import_readiness_scales.py
```

The CI install command now includes the separate Flask/API requirements. Full source-fidelity tests still need the authorised private references and some privacy integration tests need pinned detector resources. Neither private references nor the GPU runtime are installed by the public workflow.

## New paths

```bash
PYTHONPATH=src .venv-api/bin/python -m pytest -q \
  tests/test_architecture_providers.py tests/test_architecture_interviews.py \
  tests/test_architecture_records.py --durations=8
```

The targeted architecture run returned **26 passed**. The provider fixtures cover Responses and Messages schemas, SDK request shapes, retry budgeting, pre-egress screening and structured tool calls. The four FN journeys exercise the real prompt, clients, controller and score validators with scripted provider output. All reached review and generated 15 indicator records. Citizen short and extended exercised a supported numeric fixture and an evidence-bearing disagreement. Organisation and technology exercised abstention in the full journeys. Additional scoped fixtures tested valid ORL and TRL numeric results and exact citations. The indicator suite independently exercised a supported numerical indicator result, exact citation rejection and invalidated evidence. The checks include a general explanation and an unsupported local operation question. Existing focused tests also exercise evidence reuse, corrections, scope, uncertainty and concern handling.

The load fixture opened independent browser owners and sent overlapping jobs with four mock workers. Each case checked per-session ordering, absence of cross-owner access, exact respondent messages after a full service restart and idempotent retry handling. The 1, 5, 10 and 50 session cases took approximately **0.6, 2.1, 4.0 and 19.8 seconds** in one run. Those times include synthetic setup, SQLite transactions and restart. They are not inference latency or provider quota estimates. Separate tests exercised an interrupted in-flight job, research authorisation, withdrawal and the synthetic aggregation rules.

## Browser

```bash
cd app
../../.tools/node-v22.23.5/bin/node --experimental-vm-modules tests/chat_conversation.test.mjs
../../.tools/node-v22.23.5/bin/node node_modules/vite/bin/vite.js build --configLoader runner
cd ..
PYTHONPATH=src .venv-api/bin/python scripts/test-fn-architecture-browser.py \
  --node ../.tools/node-v22.23.5/bin/node
```

The Vue component suite passed **22 tests** and the production build passed. The browser check uses a temporary loopback Vue/API pair, a mock provider, SQLite and the pinned local privacy detector. The detector exposed a false positive on the word “Mark” in the authored system prompt. The system prompt was reworded, and a real-detector regression now screens the prompt. Separate false positives on the fixed research version fields and generated transcript message references were corrected at their exact metadata positions. Arbitrary values and respondent prose stay screened. The first sandboxed loopback probe failed because socket access was restricted. The final Firefox run used the permitted loopback path and passed free-text onboarding, the registered drone explanation, pause, refresh and resume, abstention review, and the participant JSON download. The exported participant payload omitted the internal indicators. The same completed session separately produced a screened research export with all 15 indicator records.

## Remaining verification

No paid OpenAI or Anthropic call ran. Neither hosted SDK nor its API key was available in the active environment. No live Qwen benchmark ran for this change. Hosted and live Qwen conversational naturalness, model semantic accuracy, repetition rate, expert score agreement, token usage, provider latency and capacity remain unmeasured. External API spending for these tests was zero. Existing live deployments were left in place.

A synthetic demonstration can use the offline mock now. For a GPT or Claude demonstration, install the optional hosted SDKs, configure an authorised model and token budget, and rerun the same journeys with deliberately fictional inputs on an isolated instance. A Living Lab pilot additionally requires an agreed retention and deletion policy, provider data-processing approval where applicable, representative browser and model checks, and FN review of scoring and any proposed aggregation. Official aggregation is disabled.

## Change inventory

The implementation adds the hosted adapters and mock runner, versioned FN prompt, batched indicator assessor, research record types, draft aggregation module, SQLite repository and migration, schema and synthetic example. It changes the Flask service and adapter, FN prompt and information execution, privacy metadata checks, Vue chat, and offline workflow. No tracked files were removed. The complete file list is reproducible with:

```bash
git diff --name-status b907e3dfed585f9ddb96ab3df4363ee1d291c45c HEAD
```
