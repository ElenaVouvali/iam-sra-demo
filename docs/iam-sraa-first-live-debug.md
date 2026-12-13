# First local browser and hosted synthetic debug interview

This guide applies to the isolated observable-assistant branch. Commands are for
an operator's private terminal. No hosted request was executed while implementing
it. Account controls, document clearance and model access remain operator tasks.
Do not paste any credential into a coding assistant, Git, URL or screenshot.

## Build and open the offline application

```bash
cd /home/elvouvali/IAM_CC/iam-sra-observable-assistant
umask 077
cd app
../../.tools/node-v22.23.5/bin/node node_modules/vite/bin/vite.js build --configLoader runner
cd ..
.venv-api/bin/python scripts/start-observable-assistant.py --mode mock --profile full --full-debug --check-only
.venv-api/bin/python scripts/start-observable-assistant.py --mode mock --profile full --full-debug
```

Verified local CPU/privacy environment is the existing `.venv-api` link; it was
not modified. Frontend dependencies likewise reuse existing `app/node_modules`.
The launcher binds API **18510** and UI **15510** on 127.0.0.1. Ports were free at
preflight; it rechecks and refuses occupied ports without stopping anything.
The real browser checks used temporary random ports. Use `--api-port`/`--ui-port`
if needed; use the values printed by that launcher for forwarding and URLs.

Open `http://127.0.0.1:15510/chat` and
`http://127.0.0.1:15510/dev/chat`. On a laptop, first forward from its terminal:

```bash
ssh -N -L 15510:127.0.0.1:15510 elvouvali@liono.microlab.ntua.gr
```

If the laptop port is busy, forward 15511 to remote15510 and browse local15511.
No Cloudflare/public tunnel is involved. `/chat` opens directly, without IAM Hub.

Open `.runtime/observable-first/operator-secrets.json` privately in a local editor.
It is mode0600, under a mode0700 directory. Use
`IAM_SRA_SYNTHETIC_ACCESS_TOKEN` in the participant access password field and the
separate `IAM_CHAT_DEV_TRACE_TOKEN` in the inspector. The API signing secret is
server-only. **Never use OPENAI_API_KEY/ANTHROPIC_API_KEY in either browser field.**
The launcher prints the file path, not secret values. Tokens remain in browser
memory; a new browser session may require re-entry. Keep the same authorised
browser profile for participant and inspector ownership.

Ctrl+C in the launcher terminal stops only its own two child services. It never
starts/stops a GPU endpoint or changes existing review services. Sessions and
usage remain in its private SQLite files. Restarting with the same runtime
retains signing/access secrets and records. Temporary-session expiry still
applies; do not promise permanent conversation recovery. Do not delete the usage
journal to evade a cap. No mock service was intentionally left running at handoff.

## Review source permission before any hosted run

The existing source bank and rubric are private, hash-registered methodological
assets. Local availability is not external-processing permission. This launcher
never sets `IAM_REMOTE_SCORING_APPROVED`, `IAM_REMOTE_SCORING_SOURCE_SHA256` or
`IAM_SHARED_SCORING_APPROVED`. Without actual approval the interview may complete
with an explicit unavailable/abstention result; that is preferable to a fake level.
No real participant or confidential source is needed for the first debug run.

To exercise retrieval with committed **fictional** material only:

```bash
export IAM_SHAREABLE_KNOWLEDGE_FILE="$PWD/eval/observable-assistant/knowledge.json"
export IAM_SHAREABLE_KNOWLEDGE_SHA256="$(sha256sum "$IAM_SHAREABLE_KNOWLEDGE_FILE" | cut -d ' ' -f 1)"
.venv-api/bin/python scripts/iamcc-knowledge.py validate --output .runtime/fictional-catalogue-check.json
```

Every passage is labelled fictional; one restricted sentinel deliberately cannot
be transmitted. Ask about the *fictional Coimbra plan in that catalogue*, not
real Coimbra deployments. The fixture never proves a real IAM-CC claim. For
actual project knowledge, use `iamcc-knowledge.py inventory`, then an explicit
operator manifest and `build --approve-local-extraction --manifest PATH --output
PATH`. Review extraction, source identities, locator, date/status, permitted use,
remote flag and sharing flag before enabling any excerpt. Default flags are false.
Do not place methodology/scoring examples in general knowledge RAG.

## Prepare a separate hosted CPU environment

The existing shared environment has not been changed to install optional SDKs.
If missing, create a private CPU-only environment; these commands download public
packages and must be run deliberately by the operator:

```bash
python3 -m venv .runtime/hosted-python
.runtime/hosted-python/bin/python -m pip install -r requirements-api.txt -r requirements-privacy.txt -r requirements-hosted.txt
.runtime/hosted-python/bin/python -m pip check
```

Do not install into Conda/CUDA/vLLM or replace the shared review environment.
Review the actual SDK versions installed (`requirements-hosted.txt` currently
bounds OpenAI2.x and Anthropic0.x); SDK-version telemetry is recorded per request.
If exact installed interfaces fail the smoke, stop and inspect before a full run.
The privacy model is local and mandatory; missing resources fail closed.

For OpenAI, in a private shell:

```bash
export IAM_LLM_PROVIDER=openai
export IAM_OPENAI_MODEL='YOUR_EXACT_AUTHORISED_MODEL'
export IAM_HOSTED_USAGE_MODE=synthetic_private
export IAM_CHAT_SYNTHETIC_REHEARSAL=1
export IAM_SRA_HOSTED_SYNTHETIC_OPT_IN=1
export IAM_SEMANTIC_VERIFY_MODE=critical
read -r -s -p 'OpenAI project key: ' OPENAI_API_KEY
export OPENAI_API_KEY
```

The key is never written by the launcher. Account/project settings must separately
have sharing disabled for this private test mode; the application does not modify
provider settings and cannot verify owner settings from the key. `store=false`
is not a substitute. No automatic fallback to another/paid model exists.
For Anthropic use `IAM_LLM_PROVIDER=anthropic`, `IAM_ANTHROPIC_MODEL`,
`ANTHROPIC_API_KEY` and `--mode anthropic` instead. For local Qwen use `--mode local`
with an independently verified authorised `IAM_BASE_URL`; the launcher neither
starts it nor establishes GPU ownership. No new GPU validation is claimed here.

Complimentary synthetic mode is a separate explicit opt-in, not the default.
Before choosing it, the organisation owner must verify the official current
eligible-model list, account/project eligibility, positive balance, remaining
allocation and sharing permission. The existing allowlist has not been expanded
beyond gpt-5.6-sol/luna. Codex access does not confer API entitlement.
Do not enable sharing for confidential documents or real participant input.
Local limits cannot guarantee free usage; tool charges and other project traffic
may count differently. No provider data-sharing settings were changed here.

## First explicit general/retrieval smoke

Review the launcher preflight without starting services:

```bash
.runtime/hosted-python/bin/python scripts/start-observable-assistant.py --mode openai --authorise-hosted --profile smoke --full-debug --check-only
```

For the explicit CLI smoke, configure the same conservative local budget gates:

```bash
export IAM_LLM_MAX_REQUESTS=6
export IAM_LLM_MAX_INTERVIEW_REQUESTS=6
export IAM_LLM_TEST_TOKEN_BUDGET=300000
export IAM_LLM_DAILY_TOKEN_LIMIT=300000
export IAM_LLM_MAX_OUTPUT_TOKENS=2400
export IAM_HOSTED_TURN_MAX_OUTPUT=2400
export IAM_LLM_RPM=12
export IAM_LLM_TPM=100000
export IAM_LLM_USAGE_JOURNAL="$PWD/.runtime/hosted-smoke/usage.sqlite"
mkdir -p .runtime/hosted-smoke
chmod 700 .runtime/hosted-smoke
# Executing either command below authorises real requests and possible charges.
.runtime/hosted-python/bin/python scripts/smoke-observable-hosted.py --execute-authorised-synthetic-call --output .runtime/hosted-smoke/general.json
.runtime/hosted-python/bin/python scripts/smoke-observable-hosted.py --execute-authorised-synthetic-call --retrieval --output .runtime/hosted-smoke/retrieval.json
```

This invokes the actual screened send/natural-turn path from an explicitly
labelled synthetic citizen fixture, not a complete interview. It saves full
screened trace, tests deterministic replay and fails if a requested lookup did
not run. The ordinary old `smoke-natural-hosted.py` remains a compatibility CLI;
use the new observable smoke for trace/retrieval checks. Never overwrite previous
trace files or retry indefinitely after authentication, budget or permission errors.
Inspect actual provider usage/dashboard after each smoke. The shared six-request
ceiling may stop the second smoke if verifier/repair consumed the allowance.
Authorize a fresh explicitly bounded experiment only after reviewing consumption.
These commands were syntax/preflight checked, **not executed against a provider**.

## Full first browser interview

Clear the smoke overrides in that private shell, then preflight the full profile:

```bash
unset IAM_LLM_MAX_REQUESTS IAM_LLM_MAX_INTERVIEW_REQUESTS IAM_LLM_TEST_TOKEN_BUDGET IAM_LLM_DAILY_TOKEN_LIMIT IAM_LLM_RPM IAM_LLM_TPM IAM_LLM_USAGE_JOURNAL
.runtime/hosted-python/bin/python scripts/start-observable-assistant.py --mode openai --authorise-hosted --profile full --full-debug --runtime .runtime/first-hosted --check-only
.runtime/hosted-python/bin/python scripts/start-observable-assistant.py --mode openai --authorise-hosted --profile full --full-debug --runtime .runtime/first-hosted
```

The full profile estimates 38 natural requests +6 scoring +38 critical checks
+6 audits +10 continuations +3 repairs=101, bounded at120 attempts. Current dry
preflight representative schema/prompt/history reservation was22,946 bytes plus
output; conservative allowance5,507,040 units at120 attempts. This is a safe
UTF-8 reservation estimate, **not actual tokenisation, price, remaining provider
quota or complimentary entitlement**. Large scoring requests may still hit the
cap and abstain. Maximum output2400, RPM12, TPM approximately91,784, durable daily
journal and interview limit apply; smaller operator overrides are respected.
Review configured limits and optional accurate input/output prices before launch.
Do not increase budget just to force a number. Requested reasoning effort is
optional and accepted only for an explicitly configured supported model;
no reasoning-effort change or speed improvement is presumed.

Use the first-live companion's fictional citizen probes: vague clarification,
rephrase, mixed noise/complaint question, project purpose, unverified local
operation, negative participation, hypothetical willingness, changed priority,
correction, pause/resume and review. Then one clean short conversation if budget
permits. These probes are not gold scores. Stop on the first critical failure.

## Inspect, flag, export, replay

1. In `/dev/chat`, unlock with the separate developer credential and select the
   exact turn. Refresh after completion; choose event details.
2. Compare context.build with prompt.build/provider.request: assembled context
   differs from permission-filtered outbound context. Check included/omitted
   original IDs and pending question before changing the prompt.
3. Follow provider output → interpretation → validate/verify → repair → commit
   → reply. Not_run/skipped/unavailable is not semantic approval. Count actual
   generations/HTTP attempts separately from wall latency.
4. Flag the turn with expected behaviour and issue category. Leave unknown unless
   the events support a cause. Notes never enter readiness evidence.
5. Export JSON and Markdown privately. Exports can contain private assembled
   methodology context, despite safe outbound filtering; do not post to GitHub
   or feed them back to a hosted coding model without source clearance.
6. Use **Replay validation offline** first. It checks recorded schema/references
   and target eligibility, makes no model calls and does not mutate the source
   session. It cannot prove semantic correctness or reproduce transport latency.

CLI alternative, with owner cookie and dev token loaded privately in environment:

```bash
.venv-api/bin/python scripts/inspect-turn.py --base http://127.0.0.1:18510 --session SESSION_ID --output .runtime/selected-trace.json
.venv-api/bin/python scripts/inspect-turn.py --input .runtime/selected-trace.json --turn 4
```

The first command requires `IAM_DEBUG_OWNER_COOKIE` and
`IAM_CHAT_DEV_TRACE_TOKEN`; dev bearer alone cannot access someone else's session.
The second is wholly offline. Never put either token in command arguments or URLs.
Follow the manual review template in the original first-live companion: first
observed divergence, relevant event IDs, suspected component, evidence affected,
severity, smallest fix and regression/retest. Preserve original traces; any live
rerun is a separate authorised, budgeted experiment, never an inspector button.

For an offline accounting report (no network or source-session modification):

```bash
.venv-api/bin/python scripts/eval-observable-traces.py .runtime/selected-trace.json
```

The documented launcher itself was also started and checked on18510/15510 with
mock inference, then stopped. Both owned children exited. This supplements the
random-port browser tests; it does not demonstrate hosted SDK availability.
