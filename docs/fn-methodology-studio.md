# IAM-SRAA — Methodology Studio implementation candidate

**Status:** private synthetic research candidate on `feat/fn-methodology-studio`. This is not a production release or evidence of research readiness. Keep it isolated from live FN services.

## What the candidate implements

A separate `/methodology` Vue route with a dedicated operator-provided credential, enabled only for private synthetic rehearsal. It retains the existing conversational interface and the existing Python assessment engine. The seven sections are grouped as Design (General Interview Guidelines, Interview Workflow, Knowledge Base and Assessment Methodology), Test (Testing Playground and Evaluation & Feedback), and Manage (Version Management).

| UI section | Working candidate behaviour |
|---|---|
| General Interview Guidelines | View the registered base prompt; edit supplemental general, citizen, organisational and technical instructions that are appended to the actual natural-interviewer prompt. Supplemental topic suggestions go through these instructions, not the registered topic bank. |
| Interview Workflow | Inspect and edit three connected FN-derived profile roadmaps: Citizen, Organisational and Technical. Select a block to edit it, drag blocks or use accessible up/down controls to reorder, and propose or remove stages. The context stage is protected. |
| Knowledge Base | Add, remove and review up to ten exact, source-linked excerpts (1,500 characters each), with source digest, locator, version, geographical scope, language and explicit remote-processing approval. Compute an original file digest locally in the browser; the file itself is not uploaded. Short text files can prefill the excerpt. The actual existing retrieval ranking and permission filters receive the additional excerpts. |
| Assessment Methodology | Edit supplemental evidence-review and profile-scoring instructions separately. The registered CRL/ORL/TRL definitions and existing citation and validation contracts remain unchanged. |
| Testing Playground | Create a real synthetic session against an immutable draft or baseline, use existing queued inference and the normal owner-bound conversation API, review cleaned privacy previews, and record question-level feedback. |
| Evaluation & Feedback | Inspect retained synthetic previews belonging to the current browser owner: raw answers, eligible answers, accepted evidence, level, outcome and feedback count; reopen a preview. |
| Version Management | Save content-addressed immutable snapshots with readable date labels and retained short identity digests, inspect changed configuration fields, publish after completed and reviewed previews for citizen, organisational and technical profiles, or restore a previously released version. Active versions affect new synthetic sessions only. Existing pinned sessions retain their version. |

Interview Workflow edits exactly three profile roadmaps. The citizen roadmap consolidates stages and probes from both the 20-minute and 35-minute registered examples, retaining their individual PDF hashes and question locators. Extended-only probes remain optional depth-sensitive guidance. The Playground duration is independent of roadmap identity; it changes exploration-depth guidance, not stage scheduling. The initial stages and question examples are projected from `configs/fn_interview.json`; the four private interview-PDF digests and rubric digest were checked against their registers on Liono. Drafts version stage names, purposes, objectives, indicative questions, conditions, contextual topics, progression guidance, safeguards and ordering. Researcher-added stages are marked as proposals and do not claim registered PDF provenance. The protected computational workflow remains in the Python harness and technical diagnostics remain available in Developer Inspector.

The selected profile roadmap is assembled into the actual natural-interviewer request. Both citizen durations receive the same roadmap; a separate duration parameter supplies depth guidance. It remains contextual guidance: there is no stage scheduler or stage-completion gate. The mandatory context stage stays first. The official readiness definitions and their stage-link field are protected. Since the specification does not register a stage-to-anchor crosswalk, the UI says so instead of inventing one; assessment continues to use the registered profile rubric independently.

Synthetic Evaluation & Feedback coverage is rendered against the exact roadmap version pinned to each preview. Registered stage identities can show the existing retrospective evidence ledger; added stages and changed objectives are explicitly marked as having no validated objective-to-evidence mapping. Coverage is not readiness and does not convert unexamined aspects into low readiness.

Each of the three profile roadmaps has a separate hosted-processing approval checkbox, initially off. Without it, a non-mock provider receives the existing compact registered guide and not edited roadmap text. The mock candidate uses the edited roadmap locally. This does not alter provider data-sharing settings or grant permission for new source processing. The Playground selects intended profile and duration explicitly, and reports the version pinned to the preview, actual profile/duration, provider mode and roadmap application state.

## Current implementation boundaries

The seven navigation sections are present. Authoring includes three structured profile roadmaps, supplemental cross-cutting and profile guidance, up to ten reviewed passages, and a hosted-retrieval toggle. Full document ingestion, a standalone structured topic-bank editor, automated semantic evaluation, controlled cross-version replay, individual researcher roles, and identity-attributed approvals are not implemented. Completed previews are not proof of scientific validity.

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

## Isolated mock candidate launch

The server is disabled by default. The maintained launcher creates separate owner-only session and methodology databases and operator credentials. The current candidate runs with a mock provider only; no provider data sharing or hosted budget is enabled.

```bash
../.venv-api/bin/python scripts/start-observable-assistant.py --mode mock --profile full --full-debug --api-port 18625 --ui-port 15625 --runtime .runtime/methodology-studio-manual-v5 --methodology-studio
```

Use a separate session database, access credential, private candidate ports, and the project's existing model/provider admission and budget controls. Keep the existing private-source approval rules. For hosted private synthetic inference, the operator must independently verify provider data sharing is disabled and explicit permission exists to send the editable guidance and approved excerpts to the provider, then set `IAM_SRA_STUDIO_REMOTE_APPROVED=1`. The code requires the provider's `synthetic_private` usage mode; complimentary/shared-data and approved-research modes are deliberately refused. `IAM_SRA_STUDIO_REMOTE_APPROVED` is an operator attestation, not a way to alter provider data-sharing settings. A mock/local candidate can run without that flag. Existing local inference does not support the hosted native knowledge-tool loop.

For a hosted Methodology Studio, pass both `--authorise-hosted` and `--authorise-studio-remote`. The second flag is disabled by default and only approves remote Studio guidance processing. It does not grant roadmap, retrieval-source, or scoring-source permission; each remains independently controlled and fail-closed.

Build with `VITE_FN_STUDIO=1`, start the command above in a persistent Liono terminal, and forward port `15625` from your laptop. Read `.runtime/methodology-studio-manual-v5/operator-secrets.json` privately on Liono for `IAM_SRA_SYNTHETIC_ACCESS_TOKEN` and `IAM_SRA_STUDIO_TOKEN`; never paste the file into a ticket or log. Both credentials remain in page memory, not browser storage. The API and UI bind to loopback only. No public tunnel is created.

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


A **Save & Test** action saves an immutable draft when needed, then opens the Playground on that saved version. The navigation groups all seven sections under Design, Test and Manage. Roadmap editing keeps objectives and indicative questions visible while conditions, extended guidance and source provenance remain expandable.

## Citizen roadmap consolidation and legacy versions

New drafts use the three-key roadmap schema (`citizen`, `organisational`, `technical`) and three corresponding source-processing approvals. The two citizen PDFs remain separate registered references; the UI preserves both hashes and locators and does not create a replacement registered source. Existing immutable snapshots are never rewritten in place. A legacy four-roadmap snapshot must not be collapsed automatically when either citizen variant contains edits; the short and extended citizen values need explicit review and reconciliation before a new three-roadmap draft is saved. The two registered citizen anchor extracts also contain wording differences at some levels (including level 6); this roadmap consolidation leaves those registered assessment inputs untouched.
