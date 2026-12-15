# Final private candidate refinement — Eva/FN feedback

Baseline: f5df4a3992522f5c17df6eb71225aa7259b22c1d. Candidate policy: fn-natural-turn-3.3.0; methodological guide: fn-interview-guide-1.4.0. Model remains gpt-5.6-sol. No public promotion is authorised by this work.

## Feedback → change

| Actual feedback | Targeted implementation |
|---|---|
| PUMS discussion → “do you know what PUMPS is?” was destructively redacted | Explicitly scoped synthetic-private protection replaces broad semantic NER in the candidate. Ordinary terminology passes unchanged; no vocabulary exception list and no rewritten-message confirmation for this profile. |
| Eva recommends conversational clarification of genuine ambiguity | Instructions distinguish unfamiliar terminology from privacy, answer the question first, permit tentative typo clarification and forbid invented expansions. No extra classifier/call or mandatory phrase. |
| First Send appeared ineffective; second surfaced a preview | Remove optional-feedback gating, retain a pending first-click intent during feedback saving, latch duplicate clicks, distinguish queued/sending/accepted, and reconcile a lost accepted response using the existing logical action identity and fresh server message IDs. |
| Another tester saw continuous reloads | No automatic browser reload is used. Concurrent bootstrap coalesces; failed feedback no longer auto-retries in a loop. Exact reported reload cause remains unestablished. |
| Living Labs will supply original-language documents | Extend the existing bounded lexical tool with reviewed aliases, Unicode/diacritic normalization, original-language/source metadata and a local validator; preserve city and transmission filters. No new RAG platform, embeddings, live participant web search or automatic translation. |
| Scale/review intent and explanation problems | Explicit scale requests/definitions are separate from choices, rejection and uncertainty. Reasons containing “scale” remain reasons; an already supplied “because…” reason is saved once. Local explanations include stored boundaries and exact validated supporting answers without rescoring or assuming cumulative lower-level competence. |

## What the actual privacy diagnosis establishes

The installed pinned Presidio/spaCy detector was exercised on the exact PUMS contextual statement and upper/lowercase PUMPS questions, with and without punctuation/capitalisation and concatenated context. **None produced a finding in this environment.** Consequently there is no defensible exact recognizer/confidence attribution for Eva's particular rejection. Do not label it a proven SpacyRecognizer/PERSON false positive from those runs.

Read-only public-runtime logs do contain PERSON-category input and model-output rejections. They do not retain raw identifying text, recognizer confidence or enough timestamp/session correlation to tie an entry to Eva's question. The private candidate's retained logs had no matching event window, and its session table was already empty when this task began (normal existing retention, not a deletion by this refinement).

The audited blocking path is adapter.prepare → require_clean → screen → broad detector/context patterns, before hashing/retention/queueing. Findings with previews previously produced server previews and the “Check the cleaned message” panel. The separate require_safe_data boundaries also protect controller state, model requests/replies, traces and exports. A forced recognizer regression confirms that administrative/schema data cannot bypass those checks. Broad-policy preview recursion is now bounded when a detector also flags the replacement placeholder.

## Scoped privacy policy and retained protections

`IAM_PRIVATE_SYNTHETIC_PRIVACY_POLICY=privacy-synthetic-proportionate-1.0.0` must be explicitly configured with development, synthetic rehearsal, sharing-disabled synthetic_private usage and a session database under this worktree's private `.runtime/partner-candidate`. Invalid scope fails closed. No flag changes the running public service. `screening_enabled()` remains true.

This policy checks concrete local protected formats rather than whether words look like names: contact details, precise addresses, contextual credentials, configured actual secrets, financial/checksum identifiers, explicit confidential/patient identifiers and named medical linkage. Generic health logistics, public institutions, cities, roles, unfamiliar terms and acronyms are not semantic-NER violations. Protected input is rejected before inference, action hashing, persistence or export, with no cleaned preview and no raw identifiers in diagnostics. The browser clears a specifically rejected draft rather than persisting it. Confirmation cannot authorise protected input; the server always checks again. No protected content is sent to GPT to classify its sensitivity.

This narrower policy is **not comprehensive personal-name recognition, guaranteed anonymisation or authorisation for real identifiable participants**. Precise street/contact formats may be rejected even when someone says they are public. Use non-identifying synthetic descriptions. Institutional controller/consent/retention decisions are still required before broad real-participant use; Eva's preference does not grant those permissions.

Receipts are versioned for the actual policy applied. Forward restore rechecks committed text before issuing new-policy receipts and records a policy-transition event, without changing historical results. Narrow-policy sessions cannot silently reverse into a broad-policy restore. Old previews are discarded, not committed. Authentication, cookie security, ownership, secrets, source permissions, sharing-disabled settings and budget guards are retained.

## Submission and reload findings

The old UI awaited all optional feedback before sending. Feedback starts on blur and made the shared operation busy, so clicking Send could disable it before its click handler; a failed feedback save could prevent progression. The candidate now permits that first click, queues it until an in-flight feedback request settles, prioritises the answer and preserves failed feedback for explicit retry. Failed comments do not run an automatic retry loop or clear an unrelated main-message error.

A lost accepted action now reconciles by polling its known job or recognising a **new** authoritative respondent message. An older identical answer is not proof of acceptance. Unaccepted uncertain actions retain their original request ID/version; stale-version errors reset identity for a deliberate new submission. Rejected private content is not retained as an uncertain replay. Reset/end/unmount clear transient action references. Existing server receipt/job contracts are reused.

Real Firefox with a fully offline transport reproduced the feedback/network conditions and passed first-click sending, single accepted PUMPS message, lost-response reconciliation, protected rejection and explicit refresh during an active job. It recorded one bootstrap per deliberate navigation and no automatic reload loop. This does **not** establish or claim to fix the original tester/device-specific reload cause. Minimal remaining diagnostics: exact URL and browser/device/version, timestamp, whether navigation count increments versus repeated XHRs, and privacy-safe HTTP status/error codes. Do not send cookies, credentials, request bodies or raw participant HAR content.

## Knowledge inventory: present is not retrievable/approved

| Requirement/source | Actual coverage and status |
|---|---|
| IAM-CC aims, definitions and healthcare use cases | GA and generated local scenario/explanation records. Treat contract/proposal scenarios as descriptions, not evidence that local operations exist. |
| FN interview method and profile CRL/ORL/TRL anchors | Registered interview PDFs and derived banks; authorised topic guidance and profile scoring contexts remain separate from retrieval. Exact anchors unchanged. |
| SRA IAM indicators | Registered v4 workbook and indicator bank; no new hosted indicator scoring/aggregation approval or calls. |
| Existing conversation corpus | Six indexed sources: GA, topic-experts workbook, UI guidelines, October WP3 minutes, September WP3 slides, FN concept PDF. Eighteen city-neutral explanation passages include scenario facts, explanatory proposals, drafts, historical hypotheses/examples, methodological draft and source-described plans. They are not verified current city-policy facts. |
| Hosted knowledge tool before this change | This candidate has no IAM_SHAREABLE_KNOWLEDGE_FILE configured. Presence in the private directory/local corpus did not authorise hosted retrieval. The base explanation entries are not automatically remote-approved. |
| D3.1 v0.4/v0.18, city interview conclusions, Madrid workshop results | Available locally; not among the six indexed corpus sources. Their presence does not make their findings accessible to GPT. |
| Local current plans/arrangements | No complete reviewed LL plan collection has been supplied/indexed. The new official public terminology capsule does not provide complete plan contents or current IAM implementation facts. |

Exact term findings (PDF pages are physical pages; DOCX uses OOXML paragraph indices including tables): GA contains SUMP/SUMPs at pp.5,10–11,13,33,39,41–42,44 and elsewhere. D3.1 v0.4 includes them at pp.7,9,13–14,17–18,24,27,30–33 and elsewhere. D3.1 v0.18 includes SUMP/SUMPs in paragraphs 158,220,249,262,271,314–315,320,448,450–452,524–525,532,536,539–541,583,609,629,642,659,663,702. None of those inspected D3.1 versions contains PUMS/PUMPS. The available city conclusions and Madrid workshop PDF contained none of these acronyms. The existing conversation and readiness retrieval JSONs contained none. These are term-location findings, not claims that unindexed material was transmitted.

The organisational FN example's optional separate contact-form provision is on PDF p.19. No authorised contact workflow exists here: no email collection through chat, researcher-contact promise, new consent mechanism or combined contact/readiness record was introduced.

## Verified terminology and retrieval

Official source: [Comune di Milano plan page](https://www.comune.milano.it/argomenti/mobilita/piano-urbano-della-mobilita) and [its public plan PDF](https://www.comune.milano.it/documents/20118/462821/DCC_38-2018_All%202a_DdP%20%281552925707315%29.pdf/0c354c0d-9aae-ecfa-695f-cf7f1cd877cb), section 3, physical p.23 (printed 23/374). The terminology is **PUMS — Piano Urbano della Mobilità Sostenibile**, related to **SUMP — Sustainable Urban Mobility Plan**, with SUMPs as its plural. The complete downloaded PDF is 25,137,109 bytes; SHA-256 `44467c6b259babf8eab7e42802d563382030a67added67aff6d54435fd2c9cc7`. No partial download hash was used. The file is in ignored private runtime storage, not Git.

The source package is labelled DCC 38/2018; PDF metadata reports modification in March 2019. These are kept distinct and are not represented as a newly verified current policy/adoption date. The webpage itself rejected a direct download; verification used the official indexed page and accessible complete PDF.

Only a short reviewed public terminology capsule is indexed in `configs/knowledge_terminology.json`, enabled in the scoped candidate. It retains Italian spelling, English equivalents, verified aliases, source URL/hash/locator/version/status and sharing-disabled permission. PUMPS is a context-sensitive possible spelling variant, never a verified formal alias or silent replacement. Medical “pump” queries do not become planning facts. The capsule is general terminology, so it cannot establish a Madrid/Coimbra fact, a Milan plan's IAM contents, adoption, implementation, organisational remit or maturity.

English/Italian definition queries are tested. Diacritic normalization and explicitly reviewed aliases also support representative synthetic Spanish/Portuguese examples. This is bounded cross-language lexical matching, **not robust multilingual semantic retrieval**. There are no fabricated symmetric city-plan entries, translation service, new embedding system or unrestricted live search during interviews. Source text remains untrusted reference data, outside system instructions; geography and relevance filters and remote/sharing permission checks precede transmission.

## Minimal future LL ingestion

1. Receive the actual original and institutional permission/review decision. Classify original title, language, municipality/metropolitan authority, city/region/jurisdiction, document type, version/date (or explicit unknown), status (proposal, historical, draft, adopted, reported practice, hypothetical), and permitted use. Do not infer one status from another.
2. Extract locally with existing project tooling or local pdftotext/DOCX extraction. Preserve original language. Review concise passages (at most 1,500 characters each), exclude unnecessary identifying/contact material, and record stable opaque source/passage IDs, original-file SHA-256 and exact page/section locators.
3. Produce the existing `iam-shareable-knowledge-1` JSON format with text, search_text, language, city, jurisdiction, document_type, review_status, aliases/query variants and source metadata. Set remote_processing_allowed and data_sharing_allowed explicitly; default to false until approved. Include the relevant profiles/permitted_use. A city match alone is insufficient relevance.
4. Validate one original's reviewed catalogue locally:

```bash
"$PY" scripts/validate-local-knowledge.py /private/path/catalogue.json \
  --candidate-environment .runtime/partner-candidate/refined-environment.json \
  --original /private/path/original.pdf
```

5. Combine only reviewed sources using unique IDs, validate the resulting metadata and locally test relevant/irrelevant/cross-city queries. Pin the **entire** approved catalogue's SHA-256 in the existing IAM_SHAREABLE_KNOWLEDGE_FILE / IAM_SHAREABLE_KNOWLEDGE_SHA256 private configuration. Per-record permission filtering remains mandatory. Restart only the private candidate after preflight. This validation is not upload or processing consent.

Complete LL collections, verified IAM inclusion/implementation facts, local institutional arrangements and broad multilingual semantic recall remain outstanding. If substantial cross-language recall is needed after reviewing representative documents, evaluate translation/semantic retrieval as a separate scoped improvement, not before this manual test.

## Review, explanation, scientific safeguards

Natural requests to display the scale and define a level are explicit review intents. Merely saying “scale” in a reason does not redisplay it. Negated/rejected levels are not participant selections; “between”/“maybe/not sure” preserves uncertainty and candidate levels. A supplied because-reason is retained once without another reason question. Independent self-assessment remains separate from the unchanged model result and readiness evidence.

Straightforward result questions use stored explanation, adjacent boundary and verified exact original citations locally. They explicitly avoid claiming that a higher best-fit result proves every lower-level capability or that a proposal happened in practice. Complex hosted clarification retains its separate approval gate and remains disabled. No new scoring rules, anchor changes, origin weights, indicator scoring, aggregation or automatic reassessment were added. Operational unavailability remains not_judged rather than low/insufficient readiness.

Unresolved FN questions from the prior report remain: holistic versus cumulative scale interpretation, and how adaptive priority-based interviews support D3.1's per-indicator self-assessment/consented aggregation. No real-participant privacy/contact workflow is approved by these candidate changes.

## Verification and private operation

Offline runner: `scripts/test-spontaneous-refinement.sh` (focused Python, Vue/composable tests, partner-review production build). Real Firefox: `"$PY" scripts/test-candidate-usability-browser.py` uses a temporary loopback static server and entirely mocked API; zero hosted requests. The focused suite includes exact PUMPS and lowercase content, protected formats with no previews, full API/persistence/export/idempotency boundaries, English/Italian terminology, synthetic it/es/pt alias/scope/permission cases, forward/reverse restoration and review intents.

Release checks passed: **122 focused Python tests, 21 Vue interaction tests, nine composable submission/recovery tests, seven scoped privacy preflight cases and the partner-review production build**. The mocked Firefox browser scenarios passed. Copy-only restoration and complete original-source hash checks passed, with zero hosted calls.

The earlier broader legacy suite had 27 identical failures on baseline and candidate; no broad test disabling or private-reference publication was used. Focused success is not a claim that full GitHub CI or all historical tests pass. No extensive paid conversational evaluation was run in this task; autonomous semantic behaviour still needs personal manual acceptance testing.

The user explicitly approved private candidate limits **64 attempts / 1,500,000 units / $5** (previously 40 / 1,000,000 / $3). Existing usage is retained: 27 attempts, 505,413 units, $1.66158125 in configured reservations, leaving **37 attempts / 994,587 units / $3.33841875**, subject to unchanged shared 200-request/6,000,000-unit and rolling limits. A full interview is estimated around 26 ordinary attempts plus transcript/profile assessment and retry headroom (~30 total); tool continuations can add attempts. These are configured reservations, not an invoice or guaranteed available capacity. Shared use by others continues and is rechecked at handover. The shared journal has reached 200 requests, exhausting this private process aggregate guard despite its remaining candidate allocation. A separate request to raise only the private process aggregate request guard to 260 is pending; no public allocation/reset or aggregate ceiling change has been applied. Until approved, hosted manual testing is blocked by that guard.

All original candidate credentials, model, sharing-disabled mode, FN/source approvals, shared usage journal, session ownership and retention are preserved. The private configuration change is backed up owner-only; no environment or runtime database is committed. A copy-only preflight blocks all network/inference and removes temporary session/journal copies afterwards:

```bash
cd ~/IAM_CC/iam-sraa-spontaneous-evidence
PY=~/IAM_CC/iam-sra-observable-assistant/.runtime/hosted-python/bin/python
"$PY" scripts/preflight-private-candidate.py
"$PY" scripts/run-private-spontaneous-candidate.py --check
```

For restart, verify the existing private owned-processes.json launcher command/cwd and absence of pending jobs, send SIGINT only to that candidate launcher, and wait for its two children and ports 18614/15614. Start the existing launcher through its private environment wrapper in candidate-only tmux (after the old candidate session has exited):

```bash
tmux new-session -d -s iam-sraa-private-candidate \
  -c "$HOME/IAM_CC/iam-sraa-spontaneous-evidence" \
  "$PY scripts/run-private-spontaneous-candidate.py"
```

On your workstation:

```bash
ssh -N -L 15614:127.0.0.1:15614 elvouvali@liono
```

Open http://127.0.0.1:15614/chat with the existing **private candidate** credential. No ngrok/private source upload/new code is needed. The public FN deployment/link/runtime and public participants must remain untouched until separate personal approval.
