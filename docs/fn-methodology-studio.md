# Configurable SRAA private candidate

**Branch:** `feat/fn-methodology-studio`
**Purpose:** private synthetic methodological review. This candidate is not a real-participant research deployment.

## Researcher interface

The authenticated application is available at `/configurable` (the older `/methodology` path remains an authenticated alias). It groups six sections under Design, Test and Manage:

- **Design:** General Interview Guidelines, Interview Workflow, Knowledge Base and Assessment Methodology.
- **Test:** Chatbot.
- **Manage:** Version Management.

Configuration edits are saved as immutable versions. Save does not start an interview or publish a version. Chatbot previews are created from the selected saved version through the Studio preview endpoint, then use the existing `ChatConversation.vue`, `useAssessment` and owner-bound interview lifecycle. The optional question-feedback panel is built in and keeps feedback separate from participant evidence. The active release only affects subsequent eligible interviews; existing sessions remain pinned to their original versions.

Citizen has one adaptive roadmap for all new Studio interviews. The model adjusts exploration to participant knowledge, priorities, experience, answers, unresolved readiness boundaries and willingness to continue. There is no separate duration selector or fixed traversal. The two original citizen PDFs remain separate provenance records. The registered citizen rubric extracts differ substantively; new Studio citizen assessment uses the unchanged source-B wording as a documented provisional common basis, pending FN review. Existing historical results are not rewritten.

Roadmap stage coverage is retrospective and version-pinned. A changed or proposed objective with no registered evidence mapping is shown as unvalidated or unexamined; it is not presented as demonstrated readiness. Unexamined aspects do not imply low readiness.

## Hosted processing permissions

Remote Studio processing is disabled unless the operator launches with the existing hosted and Studio authorisation gates. Roadmap scope is separately supplied through repeated `--approve-studio-roadmap` options. For the currently authorised candidate, the operator configuration explicitly lists `citizen`, `organisational` and `technical`. Stored draft approval flags do not grant permission. The same operator scope does not approve any knowledge excerpt, scoring source, data-sharing setting or financial expenditure.

Knowledge retrieval remains permission-aware and source-integrity checked. New entries default to withheld. The mismatched catalogue is intentionally not loaded. Original documents are not uploaded through the excerpt editor; file hashes are calculated in the browser, and only the reviewed excerpt and metadata are stored. No full-document ingestion or vector database is used.

## Private hosted runtime

The isolated Liono candidate uses API port `18625`, UI port `15625`, OpenAI `gpt-5.6-sol`, `synthetic_private` mode and the pre-existing aggregate usage journal. Runtime files and credentials stay under the ignored owner-only `.runtime/methodology-studio-hosted-v1` directory. Do not copy its databases or credentials into source control. The original FN service is a separate deployment and is not changed by this candidate.

For a private laptop connection:

```bash
ssh -N -L 15625:127.0.0.1:15625 elvouvali@liono
```

Open `http://127.0.0.1:15625/configurable`. Retrieve interview and Studio access codes privately from `.runtime/methodology-studio-hosted-v1/operator-secrets.json` on Liono. Do not print or transmit the file contents in terminal logs, chat or source control. Access codes are not provider credentials.

The current aggregate journal is configured for at most 216 requests and 6,000,000 reserved tokens. Those limits are ceilings, not monetary approval. The recent candidate interaction already consumed one request. Do not raise limits or infer a USD allowance from token ceilings. Check the journal and obtain explicit spend approval before further hosted testing.

## Public access status

No public tunnel is activated. The original FN hostname must not be reused. The installed ngrok binary and configuration were found, but the configuration contains no second endpoint or assigned hostname. Before public activation, the operator must assign a separate hostname through the already-authorised ngrok account. Do not purchase or change the account plan without approval. External authentication, origin, cookies, same-origin API and diagnostics exposure must be checked against that new hostname before distribution.

## Validation

Offline and browser component checks should be run from this worktree using the existing Liono environments. Browser-based Firefox checks require a working headless browser in the execution environment; report a launch failure as blocked, not passed. A successful frontend build or mock interaction does not establish hosted conversational quality or scientific validity.

## Technical boundaries

The Python harness retains privacy screening, session ownership, CSRF/origin checks, exact version pinning, assessment/source permissions, evidence provenance, persistence, release gates and rollback. Technical diagnostics remain outside the researcher navigation. Human review remains necessary for methodological quality, rubric differences, private source permissions and release approval.
