# IAM-SRAA — Methodology Studio implementation candidate

**Status:** source overlay prepared for `ElenaVouvali/iam-sra-demo`, branch `fix/fn-assessment-lifecycle-20261218`, exact commit `d51d47d8a8b4c12346f48e193632d7de731f7c9f`. GitHub refused creation of the proposed feature branch (HTTP 403, `Resource not accessible by integration`); nothing was pushed, committed remotely, merged, or deployed. The local overlay is not a verified production release.

## What the candidate implements

A separate `/methodology` Vue route with a dedicated operator-provided credential, enabled only for private synthetic rehearsal. It retains the existing conversational interface and the existing Python assessment engine. The seven sections are:

| UI section | Working candidate behaviour |
|---|---|
| General Interview Guidelines | View the registered base prompt; edit supplemental general, citizen, organisational and technical instructions that are appended to the actual natural-interviewer prompt. Supplemental topic suggestions go through these instructions, not the registered topic bank. |
| Interview Workflow | Select lifecycle nodes to inspect their roles; enable or disable the existing hosted retrieval operation for the selected version. Mandatory stages remain protected. |
| Knowledge Base | Add, remove and review up to ten exact, source-linked excerpts (1,500 characters each), with source digest, locator, version, geographical scope, language and explicit remote-processing approval. Compute an original file digest locally in the browser; the file itself is not uploaded. Short text files can prefill the excerpt. The actual existing retrieval ranking and permission filters receive the additional excerpts. |
| Assessment Methodology | Edit supplemental evidence-review and profile-scoring instructions separately. The registered CRL/ORL/TRL definitions and existing citation and validation contracts remain unchanged. |
| Testing Playground | Create a real synthetic session against an immutable draft or baseline, use existing queued inference and the normal owner-bound conversation API, review cleaned privacy previews, and record question-level feedback. |
| Evaluation & Feedback | Inspect retained synthetic previews belonging to the current browser owner: raw answers, eligible answers, accepted evidence, level, outcome and feedback count; reopen a preview. |
| Version Management | Save content-addressed immutable snapshots, inspect changed configuration fields, publish after completed and reviewed previews for citizen, organisational and technical profiles, or restore a previously released version. Active versions affect new synthetic sessions only. Existing pinned sessions retain their version. |

## Apply to a clean isolated checkout

Transfer or extract the ZIP outside the repository. The installer refuses a dirty checkout or any HEAD other than the exact reviewed commit. It validates every textual integration anchor and compiles the patched Python files before writing. It does not run Git mutations, upload data, or invoke a model.

From your existing clone (not the live process directory), create a disposable feature worktree:

```bash
git fetch origin fix/fn-assessment-lifecycle-20261218
git worktree add -b feat/fn-methodology-studio ../iam-sraa-methodology-studio d51d47d8a8b4c12346f48e193632d7de731f7c9f
cd ../iam-sraa-methodology-studio
python /absolute/path/to/iam_sraa_studio_patch/apply.py . --check
python /absolute/path/to/iam_sraa_studio_patch/apply.py .
git diff --check
git status --short
```

The new files are untracked until you add them. Review all changes before committing. A Git worktree does not include ignored private reference files; use the established operator process to make only the authorised, registered source files available. Do not copy real-participant session databases, provider secrets, or the live deployment environment into the candidate.

## Validation before any hosted run

Use the existing project Python environment and the same dependency versions as your tested candidate. The overlay introduces no new Python or npm dependencies.

```bash
PYTHONPATH=src python -m pytest -q tests/test_methodology_studio.py
PYTHONPATH=src python -m pytest -q
npm --prefix app ci
VITE_FN_STUDIO=1 npm --prefix app run build
```

Run the existing privacy, assessment-permission, session-restoration and browser regressions. Use mock/offline testing first. Verify both positive and negative authentication cases, normal participant-session isolation, version restoration after a process restart, and whether actual request traces contain only the selected guideline for each stage. Test the retrieval toggle, remote-denied excerpts, city filtering, source provenance and privacy screening against the real installed NLP resources. Run a synthetic baseline and a changed version with the same fictional answers, including an abstention and an unavailable assessment. Check that release is blocked before all three completed previews and that rollback leaves previous sessions unchanged. Test current onboarding edge cases (free-form perspective and non-English city). These are acceptance requirements, not results already obtained in this environment.

## Enable only on a separate private candidate

The server is disabled by default. Configure a new private database directory and a separate studio access secret through the established private operator environment. Do not add any secret to Git or embed it in Vue.

```bash
install -d -m 700 "$HOME/.local/share/iam-sraa-studio-candidate"
export IAM_SRA_STUDIO_DB="$HOME/.local/share/iam-sraa-studio-candidate/methodology.sqlite"
export IAM_SRA_STUDIO_ENABLED=1
export IAM_CHAT_SYNTHETIC_REHEARSAL=1
# Supply IAM_SRA_STUDIO_TOKEN privately, at least 32 characters and different
# from the interview, developer, research-export and cookie credentials.
```

Use a separate session database, access credential, private candidate ports, and the project's existing model/provider admission and budget controls. Keep the existing private-source approval rules. For hosted private synthetic inference, the operator must independently verify provider data sharing is disabled and explicit permission exists to send the editable guidance and approved excerpts to the provider, then set `IAM_SRA_STUDIO_REMOTE_APPROVED=1`. The code requires the provider's `synthetic_private` usage mode; complimentary/shared-data and approved-research modes are deliberately refused. `IAM_SRA_STUDIO_REMOTE_APPROVED` is an operator attestation, not a way to alter provider data-sharing settings. A mock/local candidate can run without that flag. Existing local inference does not support the hosted native knowledge-tool loop.

Build the frontend with `VITE_FN_STUDIO=1` (and the other appropriate existing private-candidate build flags). Open `/methodology` on that candidate. Enter the ordinary private interview access code if needed, followed by the separate studio credential. Both are kept in page memory, not browser storage. The new server routes still use the existing origin/CSRF checks and cookie owner binding. The route is not linked in the participant UI. There is no new permission to see other browser owners' interviews.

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

1. This is a **first implementation candidate**, not the complete production methodology administration system. No complete clone was accessible in the execution environment, so full integration, Vue compilation, actual model invocation and real privacy-detector runs have not been performed. The installer anchors were checked against the GitHub file contents; the new isolated Python module has 18 passing unit tests; the Vue JavaScript section passes `node --check`.
2. The existing free-form perspective and city-registration bugs are **not corrected by this overlay**. The preview dashboard exposes the evidence-count mismatch, and release checks reject no-evidence/non-run outcomes. Resolve those onboarding state-transition problems before handing the tool to FN as an independently reliable instrument.
3. Editing uses supplemental guidance, not unrestricted replacement of the full system prompt, the official topic banks, scoring definitions, arbitrary code or workflow edges. Prompt conflicts still require human review. The only execution setting in this release is hosted retrieval on/off. A clickable flowchart is not a programmable conversational decision tree.
4. Knowledge management is reviewed-excerpt registration with local digest calculation, **not automatic full PDF/DOCX ingestion** or source verification. The human reviewer must verify the exact excerpt and permission. Existing privacy filters may reject new source metadata or instructions; test with the actual detector and do not weaken privacy to work around false positives.
5. The release gate requires completed, reviewed synthetic previews for all three profiles, with an actual validated score or a specific model abstention. It is not a scientific-validation certificate or an automated behavioural regression suite. No repeatable persona batch runner, evaluator or cross-version statistical comparison has been connected to the studio UI yet.
6. Evaluation is limited to retained, owner-bound synthetic previews; no cross-user participant-data analytics, durable research feedback collection beyond existing retention, semantic repetition/leading-question metrics or automated feedback triage is implemented. No real participant records are collected or exposed by the new dashboard.
7. A separate shared studio credential protects the first candidate; individual FN researcher accounts, editor/approver roles and identity-attributed audit logs are follow-on requirements. Do not expose the studio publicly or enable it for real data. A human with publish rights can still introduce poor methodological instructions; the existing validation layer is necessary but does not guarantee scientific correctness.
8. The live deployment script's reviewed-transition allowlist is not modified. Do not force this candidate through that production deployment path. An operator must review, test and explicitly approve a future release and migration.

## Commit only after review

```bash
git add app/src/components/MethodologyStudio.vue app/src/router.js \
  src/iam_sra/methodology_studio.py src/iam_sra/api/__init__.py \
  src/iam_sra/api/service.py src/iam_sra/api/adapter.py \
  src/iam_sra/conversation_client.py src/iam_sra/chat_score.py \
  src/iam_sra/knowledge_tool.py tests/test_methodology_studio.py \
  docs/fn-methodology-studio.md
git diff --cached --check
git commit -m "Introduce private FN methodology studio candidate"
git push -u origin feat/fn-methodology-studio
```

Open a draft pull request against `fix/fn-assessment-lifecycle-20261218`, not `main`, and keep the live service unchanged until the acceptance tests are complete.
