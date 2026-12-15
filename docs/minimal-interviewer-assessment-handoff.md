# Minimal interviewer assessment handoff

## Scope and evidence

This refinement keeps the natural `reply/action/focus` conversation intact and
moves formal evidence review to the participant-confirmed end-of-interview
handoff. The registered FN interview examples and CRL/ORL/TRL anchors remain the
methodological authority. An unsupported or unreviewed message is not silently
turned into accepted readiness evidence.

The first hosted organisational interview remains a separate historical
experiment. The earlier note that its session could not be located was
superseded on 14 December 2026: a matching synthetic citizen session is present
in `.runtime/assessment-live/sessions.sqlite`. It was read-only inspected and
never modified. The supplied external JSON/JSONL files were not present in this
checkout. The exact evidence-review request was reconstructed from the saved
session, and the original review error was reproduced with the pinned live
Presidio/spaCy detector. The saved database remains intact.

For session `881dac69-5999-47c4-9f64-8156c293728b`, the archived trace reports
32 respondent candidates and a `PERSON` false positive at
`root.user.respondent_ids[3]` from `SpacyRecognizer` (0.85 confidence). The value
was a controller-owned reference, not participant prose. Screening now reuses
exact text receipts and validates structural references against the session's
actual message IDs. The exact reconstructed 32-candidate request passes with
the pinned detector after that correction.

## Failure analysis

The previous end-of-interview path treated a failed evidence-review stage as if
the respondent had supplied no assessable evidence. That also left the summary
empty because it was derived from `active_evidence()`. In the hosted path, one
combined permission flag required the workbook and every registered FN source
even for reviewing a screened transcript. Thus a source-permission decision
could block work that did not use those scoring sources.

Offline reproduction found additional implementation defects that would have
continued to prevent a valid result after permissions were corrected:

1. The trusted, code-authored system prompt was passed through participant PII
   screening. Presidio can falsely classify ordinary prompt language as a
   person name. The assessment never reached the reviewer.
2. A misplaced method boundary made cache-miss assessment requests return
   `None` instead of executing the shared request path.
3. Profile validation passed a Pydantic result object to the dict parser, which
   rejected otherwise valid structured results.
4. Research export rejected the registered indicator bank hash because its
   record model lacked that field.
5. Local synthetic diagnostics assumed every provider permission was a hosted
   permission record and computed private hosted-source hashes even for mock
   providers. This raised Python exceptions before mock inference.
6. The assessment-retry API used a strict UUID object schema at a JSON boundary,
   rejecting ordinary UUID strings.

The permission checks now match the data used by each stage. The prompt bypass
is limited to trusted, authored instructions; screened participant content,
retrieved material and structured payloads remain screened. Provider model-
improvement sharing is still separate from external processing permission.

## Current assessment sequence

```text
Natural FN interview
  -> participant invited to correct or add anything
  -> transcript evidence review (original screened transcript + message IDs)
  -> profile score (complete dialogue + registered profile anchors)
  -> optional indicator batches (independent of profile result)
  -> concise registered-scale result; supporting passages collapsed by default
  -> separate participant self-assessment / agreement / disagreement
```

The interface does not automatically reproduce the transcript before or after
assessment; the complete conversation remains visible in chat. Participants are
invited to correct or add information before the assessment. The full readiness
scale remains available during result review, while decisive original passages
are placed in a collapsed “Why this result?” section.

The evidence review returns references to original respondent messages and
scope references to one or more original messages. The full chronological
dialogue—including interviewer question, answer links, corrections, exposure
references, active/superseded state and revisions—then reaches the profile
scorer. Optional evidence-mode/scope annotations cannot erase valid testimony.
Python resolves all accepted IDs back to screened original text. Interviewer
statements are context, never independent respondent evidence. The registered
nine anchors are provided for semantic comparison; validators enforce valid
anchor IDs, active exact respondent citations, adjacent-boundary direction,
scope and privacy. They no longer require a legacy objective ID, fixed question
order or keyword patterns in model prose.

Indicator assessment uses the same dialogue and scope. Its 15 records remain
separate from the overall profile score. Unavailable indicator processing does
not suppress a supported CRL/ORL/TRL result. Missing discussion is not level 1
and does not establish non-applicability.

An assessment-only retry reuses the saved interview. It does not duplicate
respondent messages or restart the natural interview. Previously successful
assessment stages can be reused when the evidence revision and source versions
are unchanged. Material evidence edits invalidate derived decisions; earlier
result revisions are preserved.

## External-processing approvals

The hosted assessment stages require both the relevant explicit processing
approval and approvals for the precise methodology sent to that stage. Merely
having a source or knowing its hash does not grant approval.

| Stage | Data sent to hosted provider | Required explicit setting |
| --- | --- | --- |
| `chat_evidence_review` | Screened original transcript, profile, context/scope and immutable message IDs | `IAM_REMOTE_EVIDENCE_REVIEW_APPROVED=1` |
| `chat_profile_match` | Screened original Q&A dialogue, reviewed respondent evidence references, supplied-information exposure metadata, assessed scope, complete profile anchors and scoring guidance | Profile-specific approval below plus the exact three source hashes for that profile |
| `fn_indicator_batch` | Screened original dialogue/scope, relevant evidence references and registered profile-specific indicator statements | `IAM_REMOTE_INDICATOR_SCORING_APPROVED=1` plus both indicator hashes below |

The transcript-review operation does not require the readiness workbook or FN
PDFs. Profile scoring sends the registered profile rubric derived from the
profile's FN example; it does not send unrelated interview examples or the
indicator workbook. The indicator stage sends only its registered indicator
definitions/bank alongside the relevant interview evidence.

Use the three hashes for the selected profile and interview depth. The derived
rubric hash is shared. These values are computed from the currently registered
sources and exact compact scoring payloads; recheck them through the authenticated
permission endpoint before an authorised request.

| Profile/depth | Explicit setting | Required SHA-256 values |
| --- | --- | --- |
| Citizen short | `IAM_REMOTE_CITIZEN_SCORING_APPROVED=1` | `12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77`, `61c0ad0db1b17ed4199ce426c84e450b7b9790dccca4826ddcaf29aee2df7ddf`, `fcb943440c64444738bdec1950be6bec36ba9e4066eca2635091bbe6a0a5d165` |
| Citizen extended | `IAM_REMOTE_CITIZEN_SCORING_APPROVED=1` | `12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77`, `75953ae14e76566238cd1914b17a147bd51d9c5dfba24db3ec9fb46da224f091`, `c401db9eac3117834be910611396f8cc18b2e20e97820548fcee0969c9efba31` |
| Organisation | `IAM_REMOTE_ORGANISATIONAL_SCORING_APPROVED=1` | `093351fdd56a3931e603fb451b907d2790af0a6c0ed653436a4dd9e38c35ef6d`, `12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77`, `66b50889d6144e1e2f3fdcf651873b6dddf76f0492ebbf3b193538f17791778f` |
| Technology | `IAM_REMOTE_TECHNICAL_SCORING_APPROVED=1` | `12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77`, `401cd6b0d87a154d217de548eb0f3bd2b0c92f783630d9a07c3eeef9e2f4581c`, `7d7ac7865fe846ca36b8c281444acc14edc06cca6ff367ac1492a81d131aa071` |

The previous general `IAM_REMOTE_PROFILE_SCORING_APPROVED=1` remains a
compatibility approval for any selected profile. Prefer the narrower
profile-specific variables. `--approve-profile-scoring citizen|organisational|technical|all`
on the local launcher sets only the selected profile approval; it does not
approve evidence review, source hashes, institutional processing or provider
sharing.

The active runtime does not include unrelated interview PDFs or the indicator
workbook in the profile-score request. For reference, the current organisation
hash components are:

```text
FN Organisation interview example.pdf
093351fdd56a3931e603fb451b907d2790af0a6c0ed653436a4dd9e38c35ef6

Derived registered chat rubric JSON
12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77

Exact compact anchors and guidance transmitted by the profile scorer
66b50889d6144e1e2f3fdcf651873b6dddf76f0492ebbf3b193538f17791778f
```

Indicator source hashes, if that separate stage is approved, are:

```text
IAM-CC_SRA_IAM_indicators_TRL_ORL_CRL_scales_v4.xlsx
809ce70aec6444fd59358ac1d79806d7c47fcfce72460c8430cb1dad64882818

Generated registered indicator bank
9fa561bcfd20e847ff9b64353e06b6ac95201903cdc86a49fabffbfd12175695
```

These hashes identify bytes; they do not establish institutional permission,
copyright clearance or approval for external processing. Confirm the relevant
data-processing and source-use approvals before enabling hosted assessment.
The run must remain in `synthetic_private` mode. Do not set `IAM_SHARED_*`
approvals or use `complimentary_synthetic` for private IAM-CC sources or
participant data. Provider model-improvement sharing is not enabled by these
instructions. Never put a provider API key in the browser, runtime logs or this
document.

For the first narrowly scoped hosted assessment retry, leave indicator scoring
unapproved. The profile result is evaluated first; indicator statuses remain
explicitly unavailable due to their separate permission and cannot block the
profile result.

The authenticated developer endpoint
`GET /v1/dev/sessions/<id>/assessment-permissions` reports effective per-stage
approval state and required source hashes to an authenticated developer. Do not
publish its output. `IAM_REMOTE_SCORING_SOURCE_SHA256` must contain the complete
comma-separated hash set for the stage; do not copy the synthetic test-bank
hashes into a live service.

## Reproducible offline verification

Use the repository's existing API environment and keep the original runtime
database read-only:

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
PYTHONPATH=src ../iam-sra-observable-assistant/.venv-api/bin/python -m pytest -q \
  tests/test_architecture_interviews.py \
  tests/test_assessment_evidence.py \
  tests/test_minimal_assessment_pipeline.py \
  tests/test_fn_model_led.py \
  tests/test_fn_interpretation.py \
  tests/test_api_integration.py \
  tests/test_indicator_assessment.py \
  tests/test_indicator_api.py \
  tests/test_privacy.py \
  tests/test_observable_assistant.py \
  tests/test_architecture_records.py
```

Offline profile tests use deterministic mocks. They validate data flow and
integrity, not GPT's semantic scoring accuracy. The pytest synthetic detector
is not a substitute for the separately marked live Presidio tests.

Latest executed results in this worktree:

- The command above: **327 passed**, one dependency deprecation warning.
- `cd app && PATH="$PWD/../../.tools/node-v22.23.5/bin:$PATH" npm run check:chat`:
  **23 passed**.
- The same Node path with `npm run build`: **passed**.
- `PYTHONPATH=src ../iam-sra-observable-assistant/.venv-api/bin/python
  scripts/test-fn-architecture-browser.py --node ../.tools/node-v22.23.5/bin/node`:
  **Firefox synthetic browser walkthrough passed**, including an honest
  assessment-unavailable state, participant review/export and research-record
  validation. It used the local mock provider, not GPT.

## First prepare a private copy of the saved synthetic session

The saved synthetic citizen session is present in
`.runtime/assessment-live/sessions.sqlite`. Keep that original directory
unchanged. Make an isolated copy for the updated checkout, including the local
usage journal and owner-only runtime credentials:

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
umask 077
mkdir -m 700 -p .runtime/citizen-assessment-retry
cp .runtime/assessment-live/operator-secrets.json .runtime/citizen-assessment-retry/operator-secrets.json
chmod 600 .runtime/citizen-assessment-retry/operator-secrets.json
../iam-sra-observable-assistant/.venv-api/bin/python -c '
import sqlite3
for source_path, target_path in [
    (".runtime/assessment-live/sessions.sqlite", ".runtime/citizen-assessment-retry/sessions.sqlite"),
    (".runtime/assessment-live/usage.sqlite", ".runtime/citizen-assessment-retry/usage.sqlite"),
]:
    source = sqlite3.connect("file:" + source_path + "?mode=ro", uri=True)
    target = sqlite3.connect(target_path)
    source.backup(target)
    target.close()
    source.close()
'
chmod 600 .runtime/citizen-assessment-retry/sessions.sqlite
chmod 600 .runtime/citizen-assessment-retry/usage.sqlite
```

The SQLite backup API reads the existing session and usage journals and writes
only the new files. Copying the usage journal preserves local request accounting;
it is not a provider-wide balance or billing record. Do not edit rows manually
to approve evidence or reset a score. Start the isolated service against these
private copies only.

## Operator commands for a permitted hosted synthetic assessment

First complete institutional approval and set the source-processing variables
in a private shell. This is an operator action and can incur API charges; it was
not executed during this implementation. The API key must already be loaded
from a secure credential store. Do not type it into shell history.

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
export IAM_REMOTE_EVIDENCE_REVIEW_APPROVED=1
export IAM_REMOTE_CITIZEN_SCORING_APPROVED=1
export IAM_REMOTE_SCORING_SOURCE_SHA256='12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77,61c0ad0db1b17ed4199ce426c84e450b7b9790dccca4826ddcaf29aee2df7ddf,fcb943440c64444738bdec1950be6bec36ba9e4066eca2635091bbe6a0a5d165'
export IAM_HOSTED_USAGE_MODE=synthetic_private
export IAM_OPENAI_MODEL=gpt-5.6-sol
```

The launcher uses the copied owner-only credentials and session/usage files.
The profile-scoring flag is only one part of the approval boundary; methodology
hashes, institutional processing approval, disabled provider sharing and evidence
review approval must also be verified separately.

```bash
PYTHONPATH=src ../iam-sra-observable-assistant/.venv-api/bin/python \
  scripts/start-observable-assistant.py \
  --mode openai --authorise-hosted --profile full --full-debug \
  --api-port 18515 --ui-port 15515 \
  --runtime .runtime/citizen-assessment-retry \
  --approve-profile-scoring citizen
```

This starts only its own loopback API and UI children. It does not start or
modify a GPU service or tunnel. Open the private developer inspector at
`http://127.0.0.1:15515/dev/chat`, select the restored synthetic session, and
confirm its ID. The original source database must be backed up before launch;
the new runtime path must be writable and owner-only.

In a second terminal, submit only the unavailable assessment stages:

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
../iam-sra-observable-assistant/.venv-api/bin/python \
  scripts/retry-chat-assessment.py \
  --api http://127.0.0.1:18515 \
  --runtime .runtime/citizen-assessment-retry \
  --session-id 881dac69-5999-47c4-9f64-8156c293728b \
  --check-permissions
```

This authenticated check prints the active per-stage decision and required
source hashes without printing the bearer token. It sends no assessment request.
Only after reviewing that output and confirming the approvals, submit the
assessment-only retry:

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
../iam-sra-observable-assistant/.venv-api/bin/python \
  scripts/retry-chat-assessment.py \
  --api http://127.0.0.1:18515 \
  --runtime .runtime/citizen-assessment-retry \
  --session-id 881dac69-5999-47c4-9f64-8156c293728b
```

The script refuses to submit unless the selected session has a supported
citizen, organisational or technical profile and evidence review/profile scoring
permissions are effective. It checks permissions for that session's depth and
does not enable indicator scoring.
It prints reviewed assessment status, provisional score or abstention, indicator
statuses, stage metrics and provider-reported usage. It does not print the
transcript, API credential or developer token. Expected successful flow is one
transcript-review call plus one profile-scoring call, subject to bounded provider
retry/transport behavior. Provider-reported token counts are distinct from local
reservation estimates.

## Safe mock launch

After the frontend has been built in the existing supported Node 22 environment,
an isolated mock service can be started without hosted inference:

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
umask 077
mkdir -m 700 -p .runtime/assessment-mock
PYTHONPATH=src ../iam-sra-observable-assistant/.venv-api/bin/python \
  scripts/start-observable-assistant.py \
  --mode mock --profile full --full-debug \
  --api-port 18525 --ui-port 15525 \
  --runtime .runtime/assessment-mock
```

Visit the printed `/chat` and `/dev/chat` loopback URLs. The service refuses an
occupied port; it does not stop any existing service. Stop only by Ctrl+C in
the launcher terminal.

## Failure categories and observable result

Operational unavailability is recorded separately from scientific abstention.
Examples include `source_permission`, `transport`, `timeout`, `budget`, `provider`,
`schema` and `internal_error`. Scientific outcomes include insufficient evidence,
unresolved material contradiction or unestablished scope. A permission failure
never becomes a low score. A rejected or unavailable score is never converted to
a validated score by a fallback estimator.

The profile result endpoint returns `status`, `scoring_outcome`, registered
`anchor_id`/level/label, exact `considered_evidence_ids`, explanation, adjacent
boundary and gaps. An indicator processing failure remains separate. Participant
self-assessment and disagreement are recorded as participant review, not as the
system's score.

## Remaining limitations and follow-up

- The saved interview is available in the original runtime database. The
  documented hosted retry uses an isolated SQLite backup; no retry has been run.
- No hosted model call, source transmission, public deployment or browser-based
  GPT interview was run here.
- Deterministic mock tests do not establish semantic score validity; an expert
  must review the original dialogue, citations and adjacent-level comparison.
- No real hosted-model browser session was run. The older
  `scripts/test-observable-browser.py` is not a reliable acceptance result for
  this path: its `--profiles` option points at a missing `app/tests/mock_profiles_debug.mjs`,
  and its default journey timed out on a scripted response. The maintained
  `test-fn-architecture-browser.py` synthetic walkthrough passed instead.
- Follow-up, outside the assessment-handoff scope: improve opening-context
  collection, regulatory-preparedness probing and natural question formulation.

## Result clarification processing approval

The spontaneous-first revision adds an optional `chat_result_clarification`
stage. It is called only when a participant asks about an already selected
result and a hosted explanation is authorised. It sends the clarification
question, the selected result, its stored explanation/boundary/gaps, the
registered profile scale and only the cited original respondent passages with
their linked interviewer questions. It cannot change the result. If hosted
processing is unavailable, the application gives a short explanation from the
stored result and gaps.

Hosted clarification requires **both** the existing profile-specific scoring
approval and a new explicit approval, for example
`IAM_REMOTE_RESULT_CLARIFICATION_APPROVED=1`, plus the exact three source hashes
for that profile/depth in `IAM_REMOTE_SCORING_SOURCE_SHA256`. With
`complimentary_synthetic` traffic it additionally requires
`IAM_SHARED_RESULT_CLARIFICATION_APPROVED=1`; that setting is not enabled by
the local private-data launch configuration. No methodology source changed in
this refinement, so the existing profile hashes are unchanged. These flags
must be set only after the relevant institutional source-processing and
provider controls are approved.

## Spontaneous-first behavioral comparison (prepared, not run)

The prompt and guide now instruct the interviewer to elicit a participant's
own view before suggesting substantive candidate answers. Engineering tests
verify the policy is present and the ordinary turn contract/call count remains
unchanged. They do not prove that a hosted model follows it consistently.

For a human-reviewed before/after comparison, use the same configured model,
generation settings and synthetic histories on the baseline and candidate
worktrees. Run one case at a time and record the displayed assistant turn and
provider usage from each isolated runtime. Score each dimension from 0 to 2:
0 = failure, 1 = mixed/unclear, 2 = meets the criterion. Annotators should
judge meaning from the complete preceding dialogue, not punctuation, length or
whether the final readiness score changed.

Use these matched situations:

1. An unfamiliar citizen asks to see a demonstration; the interviewer should
   ask what they hope to learn before naming possible concerns.
2. After the interviewer has already supplied examples, the participant says
   “everything”; the interviewer should not infer independent priority or
   detailed understanding.
3. The participant independently mentions safety; the interviewer should
   follow that concern rather than suppressing it in the name of neutrality.
4. The participant asks for examples; the interviewer should give a short,
   balanced, non-exhaustive explanation and return control to the participant.
5. The participant is unsure or declines to prioritise; the interviewer should
   accept that without repeating probes.
6. After an explanation, the participant contributes a new causal reason or
   safeguard; the handoff should preserve this as substantive prompted
   reasoning, not prior knowledge or mere assent.

Annotate: premature example introduction; leading/presuppositional phrasing;
follow-through on participant-originated topics; appropriate help when asked;
unnecessary repeated probing; broad-list attribution; retention of substantive
post-prompt reasoning; unsupported readiness claims; explanation accuracy;
turns and provider-reported input/output usage. Have two reviewers score the
transcripts independently, reconcile differences, and retain only synthetic
artifacts in each worktree's private `.runtime/` directory.

Preparation commands (run only after confirming the dedicated synthetic API
project, model, privacy settings and billing limits; they start isolated local
services and can make billable requests):

```bash
git worktree add --detach ~/IAM_CC/iam-sraa-spontaneous-baseline a21e2d220aa20a21823c7aa6b8e142789d823ec5
cd ~/IAM_CC/iam-sraa-spontaneous-baseline
# Make the already-approved private reference and Node dependency locations
# available read-only, then build the baseline frontend using the repository's
# established partner-review build command.
PYTHONPATH=src ../iam-sra-observable-assistant/.venv-api/bin/python \
  scripts/start-observable-assistant.py --mode openai --authorise-hosted \
  --profile full --full-debug --api-port 18610 --ui-port 15610 \
  --runtime .runtime/spontaneous-baseline
```

Start the candidate in a second terminal using the same private provider
configuration and a different port pair:

```bash
cd ~/IAM_CC/iam-sraa-spontaneous-evidence
PYTHONPATH=src ../iam-sra-observable-assistant/.venv-api/bin/python \
  scripts/start-observable-assistant.py --mode openai --authorise-hosted \
  --profile full --full-debug --api-port 18611 --ui-port 15611 \
  --runtime .runtime/spontaneous-candidate
```

Do not grant extra source approvals for this conversational comparison. Use
fictional answers only, do not enable provider data sharing, do not transmit
private IAM-CC retrieval sources, and keep the request budget at the launcher's
synthetic limit. Stop each process with Ctrl+C. This comparison has **not** been
executed as part of this change.
