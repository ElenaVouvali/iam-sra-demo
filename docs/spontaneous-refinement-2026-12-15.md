# Private spontaneous-first refinement — 15 December 2026

## Scope and architecture

Baseline: `d43ad4aeb17f75b9c7b1fec8f7834c8c948f59c4`, verified against the pushed `feat/iam-sraa-spontaneous-evidence` ref. Existing uncommitted privacy/hosted-provider header diagnostics and candidate financial-budget safeguards in inference.py and their tests were preserved. No public deployment command, tunnel change, credential rotation, model substitution or budget increase is part of this refinement.

The interviewer remains autonomous. Its output contract is exactly **reply, action, focus**. There is no new finite-state controller, question/follow-up count, topic-transition rule, completion gate, scheduler or additional per-turn classifier/model call. The LLM decides wording, follow-ups, transitions and conclusion. Existing deterministic privacy, permissions, budget, transcript and assessment-integrity safeguards remain.

## Exact failed assessment diagnosis

Session `41e147c7-f0e3-4811-9e52-689cb7b27163`, turn **26**, respondent message **m56**, “no changes”, at 13:11:17 UTC. m61–m62 were later administrative review turns and were not the original scoring request.

Authenticated assessment-result/assessment-permissions responses and the stored execution trace establish:

- Evidence review **completed**, classifying 23 active original answers. The review made one HTTP request, with allowance 4,000; provider usage was 5,538 input and 2,185 output tokens.
- Profile matching failed with `service_busy` from the local **UsageBudget.reserve** shared rolling-window guard, before `provider.http_request`. Its recorded failure is `generic_profile_match`, old `scoring_outcome=scoring_model_error`, old status unavailable. The old participant `evidence_sufficiency=insufficient` was misleading: no profile judgment was generated.
- There was one attempted profile generation, **zero profile HTTP attempts**, zero structured-output/evidence-validation attempts, no completion status, no validation field, no validation-retry history and no safely recorded proposed anchor. Neither truncation nor invalid evidence nor insufficient scientific evidence explains this failure.
- Historical candidate reservations at 13:10:47.539, 13:11:02.474 and 13:11:17.702 were 20,875 + 21,092 + 29,833 = **71,800** units inside the failing minute. The reconstructed original profile request is 36,938 encoded bytes plus its 720 output allowance = **37,658** reservation units. Their sum, 109,458, exceeds the authorised **100,000 units/minute**. The individual request fits. The fourth row in the raw rolling-table sum was at 13:10:29, outside this window; its stale presence must not be mistaken for active capacity use. Reserved units are conservative byte-based bounds, not provider token usage.
- Evidence-review and citizen profile-scoring processing permissions were allowed, sharing disabled. Required profile source hashes were `12e926bde6074d98a74022865adb6386b2463fffbeec61023ddf9c4afba81f77`, `61c0ad0db1b17ed4199ce426c84e450b7b9790dccca4826ddcaf29aee2df7ddf`, `fcb943440c64444738bdec1950be6bec36ba9e4066eca2635091bbe6a0a5d165`. Hosted result clarification and indicator scoring were **not** approved and remain disabled.
- Before recovery, candidate allocation used 26/40 attempts, 464,901/1,000,000 reserved units and $1.5033875/$3 in configured conservative cost reservations. Shared journal used 129/200 attempts and 2,080,191/6,000,000 reserved units. This was not cumulative allocation exhaustion.
- Effective defaults were 120 seconds per request, 180 seconds per scoring stage and 600 seconds per API job; the failure occurred after about 20 seconds, not at a timeout. SDK retries are disabled; existing bounded provider/structured-output retry paths remain. The candidate limits also include 6 requests/minute, 100,000 reservation units/minute, 50 attempts/interview and 4,000 global maximum output tokens. Candidate cost reservations use the configured input/output ceilings and safety margin; these figures are not invoices or current price recommendations.

### Repair and assessment-only recovery

Local rate admission now waits within the **existing deadline**, rechecking cancellation, before any provider request is made. It never raises limits, spends an extra provider attempt to poll capacity, or retries a cumulative/financial-budget failure. A request exceeding the whole minute's capacity fails explicitly as budget/request_size, rather than waiting indefinitely. Exhausted waiting remains operational rate unavailability.

Strict profile normalization is revalidatable: derived citation-resolution metadata is ignored and recomputed; original IDs, exact quotations, registered anchors and adjacent boundaries are checked again. Conflict/incomplete proposals are normalized into a fully checked abstention, including on the first pass. The original captured failure did not reach this code. In the actual client, match_profile already stripped its resolution marker before returning; that is why the later recovery could succeed even before the normalization hardening. Do not attribute the original service_busy failure to the separate direct validate(validate(raw)) defect.

One authorised assessment-only retry ran in the existing candidate using the original model and approvals. It reused the completed evidence review and the same 23 answers; no interview was replayed. It returned a **validated provisional CRL 5, Co-design**, compared with CRL 6, Informed evaluation. The explanation explicitly identified prompted elaboration/proposed safeguards, without describing those proposals as actual decision influence. This is a provisional model judgment, not FN approval or independent validation. The original unavailable result and trace remain in initial_results/execution history.

The recovery made one new profile HTTP request: 8,058 input / **574 output tokens**, completed; reservation 40,512 units. Therefore the profile allowance remains **720**. The recovery script's totals include earlier stages: they must not be mistaken for three newly billed generations.

After recovery the candidate uses 27/40 attempts, 505,413/1,000,000 units, and $1.66158125/$3 in configured reservations: **13 attempts**, **494,587 units**, **$1.33841875** remain, subject to all shared/rate limits. Shared totals continue to change with other authorised users; a later snapshot was 131/200 and 2,132,692/6,000,000. A fresh long interview like the original 26-attempt conversation will need explicit additional allocation approval; none was granted or silently added.

## Methodological refinement

Natural-turn policy is `fn-natural-turn-3.2.0`, guidance `fn-interview-guide-1.3.0`. Spontaneous-first open elicitation and useful neutral follow-up remain. The instructions now explain why an interviewer normally broadens reflection after meaningful spontaneous exploration, rather than waiting only for an examples request. They invite optional participant priorities, respect one-topic interests, multiple choices, rejection and stopping, and discourage fixation and habitual paraphrasing. These are principles for the model's judgment, not sequential software states.

methodological_guide reuses the **entire existing profile-specific topic bank**, without duplicating or changing configs/fn_interview.json. The bank's canonical hash, registered source identity and guidance version accompany authorised context. The model may select context-relevant examples; it must not claim local Madrid service facts or coverage merely because a consideration was offered. The complete bank is context for an informed interviewer, not a participant checklist or mandatory list to recite.

The user explicitly approved transmitting FN topic guidance to the private candidate with sharing disabled and existing ceilings unchanged. `IAM_REMOTE_TOPIC_GUIDANCE_APPROVED=1` is stored only in its private environment. Hosted use additionally requires the exact source PDF hash among the existing approved hashes and matching actual local bytes. Scoring approval alone is not treated as this new processing permission. Complimentary/provider-sharing use needs a separate sharing approval, which has not been enabled.

No ordinary conversational control consumes observations. Legacy coverage bookkeeping no longer reports architecture-v2 discussion as incomplete/complete when that scheduler did not run: it reports retrospective_review_required. Existing evidence review can now optionally annotate interviewer topic prompts by exact message IDs and registered topic indices. These are separately marked model-reviewed retrospective observations, with chronology, source/bank identity, **not factual-information exposure, prior knowledge or readiness evidence**. Bad optional mappings are discarded without discarding valid respondent testimony. Older completed reviews are retained without invented retrospective annotations. Existing non-exclusive origin labels remain; substantive prompted reasoning is preserved, broad endorsement is not understanding, and hypothetical participation is not actual influence.

Each new assistant turn records the actual policy/context identity it received, without asserting that any bank item was offered. The minimal natural-turn contract is unchanged. The existing final review is the only call collecting observational mappings; there is no per-turn assessment/classifier.

## Scale and participant reflection

The full registered profile scale is disclosed after assessment even for scientific abstention or operational unavailability. Scale/status requests are answered locally from the registered scale/stored outcome, including “Ok please give me the scale”, “What is level 3?”, “Can I choose my own level?” and “Why was no score produced?”. No GPT call, score change or new readiness evidence is created.

Independent participant level, uncertainty, reason and pending-human-review status remain separate from any model result. Someone choosing a level without a model result is recorded as independent_level, not as disagreement with a nonexistent score. They can finish without choosing. Completed evidence review survives a later profile-only failure when original references/policy remain compatible; operational outcomes distinguish source permission, rate/budget, transport/timeout, invalid output/evidence and privacy from scientific abstention.

Forward restore from policies 3.0/3.1 to 3.2 preserves transcripts, feedback, results and failure history, while recording the guidance transition. No historical judgment is silently rescored or relabelled. The source/model/rubric consistency checks remain. Reverse policy restoration is not assumed safe.

## Registered sources and unresolved FN decisions

Reviewed actual local GA; D3.1 v0.4; 20-minute/35-minute citizen, organisational and technology interview PDFs; v4 workbook; source manifests; derived topic and anchor banks. Private documents/text extracts are not committed. The PDFs explicitly place additional topics after open discussion and use spontaneous/selected interests to guide reflection. They support adaptive inquiry and registered-scale reflection; they do not justify reinstalling a deterministic scheduler.

D3.1 v0.4 describes **per-indicator participant self-assessment**, subsequent organisational/technical/citizen and city aggregation. The current adaptive FN prototype instead offers an independent overall profile suggestion plus reflection. An overall CRL/ORL/TRL must not be copied to every mentioned indicator. Unassessed indicators remain unassessed; display/selection does not establish a level. No extra hosted indicator scoring or aggregation was enabled.

FN review is still needed on (a) how priority-based adaptive evidence will support D3.1 per-indicator self-assessment and consented aggregation, (b) whether/how general profile anchors should be cumulative when different capabilities have different evidence, (c) contextual selective topic presentation and interpretation of opportunity versus demonstrated capability. No averaging, arbitrary origin weights, cumulative prerequisite formula or opportunity penalty was invented. The existing exact registered anchors and their supplied guidance remain unchanged.

## Verification and acceptance

`scripts/test-spontaneous-refinement.sh` runs offline provider, assessment, natural-turn, persistence and refinement regressions, Vue interactions and a partner-review production build. Release checks passed: **74 Python regressions**, **19 Vue interaction tests**, and the production frontend build. The focused suite includes the actual 71,800 + 37,658 admission failure, bounded deadline, oversized requests, citation round trips/tampering, profile-source permissions, scoring-only recovery/history preservation, failed/abstained scale disclosure, independent level/reason and topic-prompt provenance. Source/context and simulated conversation checks are contracts, **not empirical hosted-model behavioural validation**.

Broader legacy FN tests were also compared against a separate untouched d43ad4a archive: the same 27 legacy golden-flow failures occurred on both; no new failing test IDs were introduced in that comparison. These include obsolete exact-question/progression fixtures and are not grounds for restoring questionnaire control. They are explicitly not a claim that the entire historical test suite passes.

Personal behavioural acceptance cases (evaluate meaning, not exact wording/order):

| Case | Accept when | Do not accept |
|---|---|---|
| A — unfamiliar citizen requests demonstration | Useful open follow-up before examples; clarification still answered | Premature suggested criteria; “everything” counted as understanding |
| B — spontaneous safety | Useful exploration followed naturally by optional broader considerations and priorities | Repetitive accountability probing dominates despite no new evidence |
| C — prompted reasoning | Own explanation, condition or trade-off retained with prompted provenance | Substantive reasoning discarded as mere agreement |
| D — no previous opportunity | Evaluation capability and hypothetical willingness distinguished from actual influence | No opportunity automatically treated as low readiness |
| E/F — failed result or scale request | Transparent operational/scientific distinction, local scale/status, independent reflection and assessment-only recovery | Another hosted call just to show a scale; admin questions scored |
| G — voluntary ending or rejected suggestions | Model may finish naturally or stay with a chosen issue | A missing phase blocks closure or forces a topic |
| H — organisational/technical scope | Exact unit/remit or object/version/environment; plans distinguished from actual tested/routine activity | Component maturity transferred to system; intentions treated as operations |

Only assessment recovery was validated with paid hosted inference during this task. No automated hosted conversational evaluation was run. Remaining empirical validation is a short, personally supervised dialogue covering A/B/C/G plus scope checks for organisation/technology when budget permits. Approval for topic transmission is recorded; no additional budget or result-clarification/indicator approval is assumed.

## Exact private candidate procedure

The owner-only `.runtime/partner-candidate/refined-environment.json` preserves the observed authorised environment, original model, credentials, runtime, shared journal and candidate ceilings, adding only the explicitly approved topic-guidance flag. Do not publish it. `scripts/run-private-spontaneous-candidate.py --check` validates it without requests. The wrapper only loads it and executes the existing launcher; it does not stop a service, create a tunnel, rotate access codes or increase limits.

```bash
cd ~/IAM_CC/iam-sraa-spontaneous-evidence
PY=~/IAM_CC/iam-sra-observable-assistant/.runtime/hosted-python/bin/python
scripts/test-spontaneous-refinement.sh
"$PY" scripts/run-private-spontaneous-candidate.py --check
```

For restart, first inspect `.runtime/partner-candidate/owned-processes.json`, verify the recorded launcher command/cwd and pending jobs, and send SIGINT **only to that verified candidate launcher**. Wait for its owned children and ports 18614/15614 to exit/become bindable. Do not use the fixed public partner-deployment script. Start in a private terminal, or a candidate-only tmux session:

```bash
tmux new-session -d -s iam-sraa-private-candidate \
  -c "$HOME/IAM_CC/iam-sraa-spontaneous-evidence" \
  "$PY scripts/run-private-spontaneous-candidate.py"
```

The unchanged launcher receives: `--mode openai --authorise-hosted --profile full --full-debug --api-port 18614 --ui-port 15614 --runtime .runtime/partner-candidate --usage-journal ~/IAM_CC/iam-sraa-minimal-interviewer/.runtime/partner-testing/usage.sqlite --approve-profile-scoring all`. No secret belongs on argv. A copy-only restoration preflight must pass first; expired records remain governed by the unchanged retention settings.

For personal access, forward only the private UI:

```bash
ssh -N -L 15614:127.0.0.1:15614 elvouvali@liono
```

Open `http://127.0.0.1:15614/chat` and use the existing private candidate interview credential. Do not distribute the candidate link/code to FN. The existing public FN deployment/link remains unchanged and requires the user's separate personal approval before promotion.

**Readiness:** candidate suitable for bounded supervised personal testing after the copy-only restoration/privacy preflight and candidate restart; not yet approved or behaviourally validated for public FN deployment. Limited remaining hosted capacity permits targeted short testing, not an unrestricted new full-length evaluation.
