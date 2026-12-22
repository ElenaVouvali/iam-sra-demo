# IAM-SRAA — Methodology Studio implementation candidate

**Status:** private synthetic research candidate on `feat/fn-methodology-studio`. This is not a production release or evidence of research readiness. Keep it isolated from live FN services.

## What the candidate implements

A separate `/methodology` Vue route with a dedicated operator-provided credential, enabled only for private synthetic use. Testing uses the existing FN conversational interview engine, owner-bound conversation API and Python assessment lifecycle. The seven sections are grouped as Design (General Interview Guidelines, Interview Workflow, Knowledge Base and Assessment Methodology), Test (Testing and Evaluation & Feedback), and Manage (Version Management).

| UI section | Working candidate behaviour |
|---|---|
| General Interview Guidelines | View the registered base prompt; edit supplemental general, citizen, organisational and technical instructions that are appended to the actual natural-interviewer prompt. Supplemental topic suggestions go through these instructions, not the registered topic bank. |
| Interview Workflow | Inspect and edit three connected FN-derived profile roadmaps: Citizen, Organisational and Technical. Select a block to edit it, drag blocks or use accessible up/down controls to reorder, and propose or remove stages. The context stage is protected. |
| Knowledge Base | Add, remove and review up to ten exact, source-linked excerpts (1,500 characters each), with source digest, locator, version, geographical scope, language and explicit remote-processing approval. Compute an original file digest locally in the browser; the file itself is not uploaded. Short text files can prefill the excerpt. The actual existing retrieval ranking and permission filters receive the additional excerpts. |
| Assessment Methodology | Edit supplemental evidence-review and profile-scoring instructions separately. The registered CRL/ORL/TRL definitions and existing citation and validation contracts remain unchanged. |
| Testing | Start a fictional-scenario interview against an immutable draft or baseline, use existing queued inference and the normal owner-bound conversation API, review privacy-screened text, complete the participant review lifecycle and record researcher question feedback separately. |
| Evaluation & Feedback | Inspect retained synthetic previews belonging to the current browser owner: raw answers, eligible answers, accepted evidence, level, outcome and feedback count; reopen a preview. |
| Version Management | Save content-addressed immutable snapshots with readable date labels and retained short identity digests, inspect changed configuration fields, publish after completed and reviewed previews for citizen, organisational and technical profiles, or restore a previously released version. Active versions affect new synthetic sessions only. Existing pinned sessions retain their version. |

Interview Workflow edits exactly three profile roadmaps. The Citizen roadmap consolidates objectives, questions, conditional probes, topics and provenance from both registered FN citizen examples. New Studio sessions use one adaptive policy: the interviewer follows the participant's knowledge, spontaneous priorities, experience, previous answers, demonstrated capabilities, unresolved readiness boundaries and willingness to continue. There is no depth choice, duration target, fixed question count, required stage traversal or duration-specific topic selection. The original source documents and hashes remain registered; the FN question/specification version and both source locators are retained. The protected computational workflow remains in the Python harness and technical execution details remain outside the FN editing interface.

The selected profile roadmap is assembled into the actual natural-interviewer request. For new Studio interviews the Citizen guide and source-topic bank are a single version-pinned context. The LLM remains free to combine, revisit or omit objectives and probes. The mandatory context establishment remains protected. Stages describe capabilities to explore, topics supply contextual probes, and the final readiness assessment uses its registered profile rubric independently. No stage-to-anchor crosswalk is invented; unregistered or modified objectives remain unclaimed in retrospective coverage.

Synthetic Evaluation & Feedback coverage is rendered against the exact roadmap version pinned to each preview. Registered stage identities can show the existing retrospective evidence ledger; added stages and changed objectives are explicitly marked as having no validated objective-to-evidence mapping. Coverage is not readiness and does not convert unexamined aspects into low readiness.

Each of the three profile roadmaps has a separate hosted-processing approval checkbox, initially off. Without it, a non-mock provider receives the existing compact registered guide and not edited roadmap text. The mock candidate uses the edited roadmap locally. This does not alter provider data-sharing settings or grant permission for new source processing. Testing selects the intended profile and reports the pinned version, established profile, provider mode and whether the edited roadmap was applied or withheld. New Citizen interviews use one adaptive policy without a duration choice or duration-specific participant language. Older sessions keep their historical policy, prompts, rubric and immutable version.

## Current implementation boundaries

The seven navigation sections are present, with the testing section named **Testing**. Authoring includes three structured profile roadmaps, supplemental cross-cutting and profile guidance, up to ten reviewed passages, and a hosted-retrieval toggle. Full document ingestion, a standalone structured topic-bank editor, automated semantic evaluation, controlled cross-version replay, individual researcher roles, and identity-attributed approvals are not implemented. Completed interviews are not proof of scientific validity.

Geographical context is stored as participant-provided, unverified text. English spaCy NER is not an acceptance gate, so lowercase and unfamiliar names are not rejected. The natural-turn response can propose an explicit perspective and optional location update in the same structured reply. The harness requires an exact quote from the latest original participant message before committing it and retains the original response as candidate evidence. Ambiguous profile text leaves the profile unresolved; early stop with no profile does not start assessment.

## Validation before any hosted run

Use the Liono API virtual environment and the existing frontend dependencies. The overlay introduces no new Python or npm dependencies. The registered private references are available through the ignored local `references/private` symlink and are not tracked.

```bash
PYTHONPATH=src ../.venv-api/bin/python -m pytest -q tests/test_methodology_studio.py tests/test_natural_conversation.py
PYTHONPATH=src ../.venv-api/bin/python -m pytest -q
cd app
VITE_FN_STUDIO=1 /home/elvouvali/IAM_CC/.tools/node-v22.23.5/bin/node /home/elvouvali/IAM_CC/iam-sra-demo/app/node_modules/vite/bin/vite.js build --configLoader runner
```

Run the privacy, assessment-permission, session-restoration and browser regressions in an environment containing the authorised private references. Use mock/offline testing first. Confirm prompt traces for each configuration stage, retrieval permission behavior, rollback, and unchanged session pinning. Acceptance requirements are not results unless recorded in test output.

## Isolated candidate launch

The server is disabled by default. The maintained launcher creates separate owner-only session and methodology databases and operator credentials. Keep this runtime isolated from the existing FN service and use mock mode for local functional checks.

```bash
../.venv-api/bin/python scripts/start-observable-assistant.py --mode mock --profile smoke --api-port 18625 --ui-port 15625 --runtime .runtime/methodology-studio-manual-v5 --methodology-studio
```

Use a separate session database, access credential, private candidate ports, and the project's existing model/provider admission and budget controls. Keep the existing private-source approval rules. For hosted private synthetic inference, the operator must independently verify provider data sharing is disabled and document institutional permission for the specific methodology and sources sent to the provider. The code requires the provider's `synthetic_private` usage mode; complimentary/shared-data and approved-research modes are deliberately refused. The `--authorise-studio-remote` option records the operator's separate approval for hosted Studio methodology processing; it cannot change provider data-sharing settings or grant roadmap, retrieval-source, or scoring-source approval.

For hosted Methodology Studio processing, pass both `--authorise-hosted` and `--authorise-studio-remote`. The second flag is disabled by default. Roadmap, retrieval-source, evidence-review and scoring-source permissions remain separate, hash-bound where applicable, and fail-closed. Provider budget configuration is not a monetary authorisation.

Build with `VITE_FN_STUDIO=1`, start only the isolated candidate in a persistent Liono terminal, and forward its UI port from your laptop. Read the candidate's owner-only `operator-secrets.json` privately on Liono for the interview and Studio access codes; never paste the file into a ticket or log. Both credentials remain in page memory, not browser storage. Bind API and UI to loopback. A public tunnel requires a second, independent ngrok domain; never point the candidate at the FN service's assigned hostname.

```bash
ssh -N -L 15625:127.0.0.1:15625 elvouvali@liono
# Then open http://127.0.0.1:15625/methodology
```

## Runtime integration

- `api/__init__.py`: initialise the private SQLite studio store before session restoration, and register gated endpoints.
- `api/service.py`: select the active configuration for new synthetic interviews, create explicitly pinned preview sessions, preserve version references on reset/restore, omit previews from ordinary owner session lists.
- `api/adapter.py`: resolve the pinned snapshot for the existing per-operation clients.
- `conversation_client.py`: combine base prompt with approved supplements; enforce retrieval toggle; pass version-specific excerpts into the existing permission-aware lookup.
- `chat_score.py`: separate supplemental retrospective-evidence and profile-score instructions.
- `knowledge_tool.py`: merge version-specific passages into the existing retrieval candidate pool without changing scope/permission filters.
- `methodology_studio.py`: strict bounded configuration, private store, content-addressed snapshots, base instrument fingerprint, synthetic gate, owner-bound preview metrics and guarded release/rollback.
- `MethodologyStudio.vue`: seven editor/test/review surfaces.
- `router.js`: optional studio route.

The session stores the version and base fingerprint in the existing `inference_configuration` provenance. The existing session serializer preserves that dictionary, and the research export already includes it. The draft instructions do not travel in participant exports. The baseline uses the existing code and default behaviour. A changed base fingerprint invalidates custom configurations until operator review; keep the version database when restoring sessions. Do not point an upgraded application at a retained candidate database without testing restoration first.

## Deliberate limitations and release blockers

1. Full-document ingestion, advanced semantic evaluations, controlled cross-version replay, statistical comparisons, individual researcher roles and identity-attributed approval audit remain follow-on priorities.
2. Context updates use one structured natural-turn call. The quote check ensures provenance and catches unsupported text but cannot independently prove the model's semantic interpretation of a genuinely ambiguous multilingual statement; the reply should clarify instead.
3. Editing uses supplemental guidance, not unrestricted replacement of the full system prompt, the official topic banks, scoring definitions, arbitrary code or workflow edges. Prompt conflicts still require human review. The only execution setting in this release is hosted retrieval on/off. A clickable flowchart is not a programmable conversational decision tree.
4. Knowledge management is reviewed-excerpt registration with local digest calculation, **not automatic full PDF/DOCX ingestion** or source verification. The human reviewer must verify the exact excerpt and permission. Existing privacy filters may reject new source metadata or instructions; test with the actual detector and do not weaken privacy to work around false positives.
5. The release gate requires completed, reviewed synthetic previews for all three profiles, with an actual validated score or a specific model abstention. It is not a scientific-validation certificate or an automated behavioural regression suite. No repeatable persona batch runner, evaluator or cross-version statistical comparison has been connected to the studio UI yet.
6. Evaluation is limited to retained, owner-bound synthetic previews; no cross-user participant-data analytics, durable research feedback collection beyond existing retention, semantic repetition/leading-question metrics or automated feedback triage is implemented. No real participant records are collected or exposed by the new dashboard.
7. A separate shared studio credential protects the first candidate; individual FN researcher accounts, editor/approver roles and identity-attributed audit logs are follow-on requirements. Do not expose the studio publicly or enable it for real data. A human with publish rights can still introduce poor methodological instructions; the existing validation layer is necessary but does not guarantee scientific correctness.
8. The live deployment script's reviewed-transition allowlist is not modified. Do not force this candidate through that production deployment path. An operator must review, test and explicitly approve a future release and migration.

Do not point this build at a live FN service or participant database. Full backend and browser acceptance suites must pass with the authorised private registered references before any research deployment decision.


A **Save & Test** action saves an immutable draft when needed, then opens Testing on that saved version. The navigation groups all seven sections under Design, Test and Manage. Roadmap editing keeps objectives and indicative questions visible while conditional probes and source provenance remain expandable.

## Citizen roadmap consolidation and legacy versions

New drafts use the three-key roadmap schema (`citizen`, `organisational`, `technical`) and three corresponding source-processing approvals. The two citizen PDFs remain separate registered references, while the interface labels them as source A and source B so their filenames do not reintroduce a participant depth choice. Existing immutable snapshots and pinned interviews are retained under the exact previous base identity and are never rewritten in place.

### Citizen scale basis pending FN review

The two registered citizen extracts each have nine levels and the same broad capability progression, but their level descriptions are not identical. The descriptions are substantively different at levels 1 and 3–9; level 2 has the same descriptive wording. Examples add contextual qualifications at several levels, including participation, information sources, safeguards, influence and continued involvement. This branch does not merge or edit the registered extracts.

For every new Studio citizen interview, the provisional assessment uses the exact, unchanged nine-level wording from registered source B, `SRAA Citizen interview example 35min.pdf` (the second registered citizen example). This common basis avoids selecting a scoring definition from an interview-depth choice and retains the more elaborated source wording. It is explicitly provisional pending FN methodological review; it is not presented as an FN-approved reconciliation or replacement for either registered example. Existing interviews preserve their original scale identity and result.
