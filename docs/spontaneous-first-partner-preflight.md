# Spontaneous-first partner release preflight

## Candidate and verified changes

Candidate source is commit `d3a394bb6d9c3915647f3a2067cad1004023fb1e` plus the deployment-preflight and shared-usage-journal changes in this branch. The reviewed runtime transition is limited to interview-policy `fn-natural-turn-3.0.0` to `fn-natural-turn-3.1.0` and guide version `fn-interview-guide-1.2.0`. `configs/fn_interview.json`, the registered readiness sources, SQLite migrations, and snapshot/database schema versions are unchanged. Assessment policy versions are stored with results, so historical scoring provenance is retained.

Forward restoration is supported only for an existing architecture-v2 session whose saved 3.0 interviewer-policy field is the sole inference-configuration difference. The migration preserves the saved transcript, message IDs, question feedback, ownership metadata, retention timestamps, completed assessments, and scoring-policy values. The compatibility check exercises restoration on a private copy.

Reverse restore was tested against the previous checkout and rejected a candidate 3.1 session with `Persisted FN session uses another inference configuration.` The deployment guard admits only the hash-locked 3.0/3.1 transition in either direction. A rollback must pass isolated restoration against the actual session database before stopping the candidate; it is allowed only when all retained sessions are readable by the previous code. After any new 3.1 sessions are saved, rollback remains blocked until a separately compatible rollback release is prepared.

## Clarification permission

The result-clarification stage remains disabled unless the deployment operator runs the check/deploy command with `--approve-result-clarification`. This flag is a distinct operator confirmation. It is rejected for complimentary/provider-sharing mode; for approved research mode it also requires the existing institutional-processing and provider-sharing-disabled confirmations. Profile-specific scoring permission and exact registered source hashes remain independently required by the runtime. The flag is not written to the previous-release environment used for rollback, and a check does not persist it. No provider data-sharing setting is modified.

After the live deployment owner has restored the service-owned environment and verified the relevant approvals, the commands are:

```bash
cd ~/IAM_CC/iam-sraa-minimal-interviewer
scripts/deploy-partner-testing.sh --check <final-tested-commit> --approve-result-clarification
scripts/deploy-partner-testing.sh --deploy <final-tested-commit> --approve --approve-result-clarification
```

The first command must pass before anyone considers the second. `--approve-result-clarification` should be omitted when that stage has not been separately approved. It never approves provider data sharing.

## Private candidate

Build the partner UI in the isolated worktree:

```bash
cd ~/IAM_CC/iam-sraa-spontaneous-evidence/app
export PATH="$HOME/IAM_CC/.tools/node-v22.23.5/bin:$PATH"
VITE_PARTNER_REVIEW=1 npm run build
```

For a hosted synthetic run, first load the already-approved provider/model configuration, source-processing approvals and the **same** request/token ceilings used by the partner deployment into a private operator shell. Never put secrets in command arguments or a tracked file. The candidate launcher can reuse the existing aggregate journal and refuses that option unless the existing budget ceilings are explicitly supplied:

```bash
cd ~/IAM_CC/iam-sraa-spontaneous-evidence
export PYTHONPATH=src
export TLDEXTRACT_CACHE="$PWD/.runtime/candidate-preflight/tldextract"
/home/elvouvali/IAM_CC/iam-sra-observable-assistant/.runtime/hosted-python/bin/python \
  scripts/start-observable-assistant.py --mode openai --authorise-hosted \
  --approve-profile-scoring citizen --profile full --full-debug \
  --api-port 18611 --ui-port 15611 --runtime .runtime/partner-candidate \
  --usage-journal /home/elvouvali/IAM_CC/iam-sraa-minimal-interviewer/.runtime/partner-testing/usage.sqlite
```

This command is not to be run until the operator has verified the budget and processing permissions. The same journal enforces cumulative request/token ceilings; do not replace it or raise those limits for the candidate. A hosted candidate uses the exact configured `IAM_OPENAI_MODEL` and provider key from the private shell. No candidate API key belongs in Git.

On the workstation, forward only the UI port:

```bash
ssh -N -L 15611:127.0.0.1:15611 elvouvali@liono
```

Then open `http://127.0.0.1:15611/chat`. The candidate API remains bound to loopback on port 18611. Do not start ngrok for the candidate.

## Current Liono readiness blockers

The session and usage SQLite files in `.runtime/partner-testing` passed `PRAGMA quick_check`; the session schema is version 2. The usage journal currently has 101 reservation rows and 1,594,322 reserved tokens. This is historical usage, not the available budget or provider-reported usage.

A read-only private copy of the session database contained no architecture-v2 snapshots labelled `fn-natural-turn-3.0.0`, so there were no live records to exercise through that migration. Forward restore was instead verified with a disposable synthetic SQLite session containing messages, feedback, ownership metadata, assessment result and timestamps. The original database was not changed; the temporary copy was removed after inspection.

The required command `scripts/deploy-partner-testing.sh --check <final-tested-commit>` was run from the actual deployment checkout. It stopped with `FileNotFoundError` because `owned-processes.json` references exited PIDs. `.runtime/partner-testing/environment.json` was also absent. The check therefore cannot capture the current process environment or verify exact model, source approvals, request ceilings, access credentials, ports, HTTPS tunnel or rollback baseline. Do not reconstruct these settings from guesswork. The owner must restore the controlled deployment environment/start the existing verified deployment before the required `--check` can pass.

The established hosted Python environment and private reference files are available. `scripts/check-privacy.py` passed with the real Presidio/spaCy resources and screened corpus when `TLDEXTRACT_CACHE` pointed to the private candidate runtime. The initial run without that cache override was blocked because tldextract attempted to write to a read-only home cache. This is why the override is included in candidate commands.

No hosted interview was run. No deployment, service restart, database replacement, access-code rotation, tunnel operation, or provider-sharing change was performed. The deployment guard preserves arbitrary runtime/schema/launcher checks and checks reverse restoration before a rollback stops the candidate. The reverse synthetic test confirms a 3.1 session is rejected by 3.0 code; that session must remain on the new implementation until a separately compatible rollback release is prepared.
