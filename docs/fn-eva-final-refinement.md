# Eva review refinement status

## Changes

- Participant questions are scoped to the actual request clause in a mixed answer. An uncertainty about road-delivery reliability no longer authorizes an unrelated road-comparison explanation when the participant asks about noise and nesting birds.
- Added a bounded, clearly qualified response for requests about noise and wildlife evidence. It does not claim that local measurements, protections or tests exist. Repeated requests receive a shorter statement of the remaining evidence gap.
- Expanded recognition of plural "how do drones work?" requests. The response refers back to the earlier definition and does not repeat it as though it answered the mechanics question.
- Priority selection can be recovered conservatively from respondent-supported topics, including a single priority, without asking the same selection question again.
- The live smoke gate can validate the requested profile subset. The synthetic respondent accepts the first optional FN educational explanation choice deterministically, avoiding a test-actor A/B parsing failure.
- Scoring retains the complete evidence and nine registered anchors while using a 720-token output limit and a bounded 512-token reasoning reserve for the final profile comparison.
- Multiple-choice prompts present only their selectable answers and submission control; the free-text composer is shown for open-response prompts.

## Verification

- Focused model-led regressions: 54 passed.
- Model-led, privacy and readiness targeted suite before the last request-scoping addition: 129 passed.
- Vue conversation tests: 21 passed.
- Vite production build: passed.
- A broader legacy Python/API suite reported 377 passed and 11 failures. The failures include canonical-order and exact wording expectations in `tests/test_fn_interview.py`; they have not been treated as passing or waived.
- No further full live interviews were run after the user's instruction to stop live testing. The earlier partial synthetic citizen run exposed the unrelated comparison/definition response and is diagnostic only; it produced no readiness result.

## Deployment boundary

The requested V100S review deployment is prepared from this branch. Its launcher is configured for the pinned Qwen3-8B FP16 checkpoint, thinking enabled, 8,192-token context and `model_led_fn`. Deployment startup performs the normal model generation probe and service checks, but no synthetic interview/scoring campaign is run. Therefore the resulting link is a review preview, not a fully live-interview-validated release. Human/FN evaluation is still required.
