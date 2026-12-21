<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { api } from '@/api'

const sections = ['General Interview Guidelines', 'Interview Workflow', 'Knowledge Base', 'Assessment Methodology', 'Testing Playground', 'Evaluation & Feedback', 'Version Management']
const profiles = ['citizen', 'organisational', 'technical']
const fieldLabels = { general: 'General conversational and methodological guidance', citizen: 'Citizen guidance and topic suggestions', organisational: 'Organisational guidance and topic suggestions', technical: 'Technical guidance and topic suggestions', evidence: 'Evidence interpretation', assessment: 'Readiness assessment' }
const nodes = [
  { id: 'input', label: 'Screen and preserve the participant’s message', type: 'Protected', detail: 'Existing privacy screening, owner binding and original-message persistence are mandatory.' },
  { id: 'context', label: 'Establish perspective and geographical context', type: 'Protected', detail: 'The current harness registers a profile and location. General language guidance can be refined, but backend onboarding logic is not configurable in this release.' },
  { id: 'interview', label: 'Adaptive LLM interview', type: 'Guidelines', detail: 'The interviewer uses the original prompt, registered methodology and your supplemental guidelines. The model chooses questions, not a decision tree.' },
  { id: 'retrieval', label: 'Optional authorised knowledge retrieval', type: 'Configurable', detail: 'Enable or disable the existing hosted retrieval tool for this version. Source permissions, city filtering and provenance checks cannot be bypassed.' },
  { id: 'handoff', label: 'Finish and checkpoint the transcript', type: 'Protected', detail: 'The existing durable handoff persists the accepted transcript before evidence review.' },
  { id: 'evidence', label: 'Retrospective evidence review', type: 'Guidelines', detail: 'The reviewer interprets original messages. The evidence interpretation instructions are editable in Assessment Methodology.' },
  { id: 'assessment', label: 'Provisional CRL / ORL / TRL assessment', type: 'Guidelines', detail: 'The assessor compares the registered anchors and validates evidence references. Official scale definitions are protected.' },
  { id: 'review', label: 'Participant review and feedback', type: 'Protected', detail: 'The participant’s judgment and the provisional model judgment remain separate.' },
  { id: 'record', label: 'Versioned research record', type: 'Protected', detail: 'The existing export retains evidence and inference provenance. Methodology versions are pinned to each new synthetic interview.' },
]
const blankPassage = () => ({ document: '', source_sha256: '', locator: '', version: '', text: '', city: '', language: 'en', remote_processing_allowed: false })
const section = ref(sections[0]), selectedNode = ref('interview')
const node = computed(() => nodes.find(x => x.id === selectedNode.value))
const interviewToken = ref(''), studioToken = ref(''), csrf = ref(''), authenticated = ref(false)
const busy = ref(false), error = ref(''), notice = ref(''), state = ref(null), config = ref(null), activeConfig = ref(null), selectedVersion = ref('baseline'), snapshot = ref(''), approved = ref(false)
const preview = ref(null), previewVersion = ref(''), answer = ref(''), questionFeedback = ref(''), feedbackQuestion = ref(''), pending = ref(null)
const dirty = computed(() => config.value && JSON.stringify(config.value) !== snapshot.value)
const passing = computed(() => profiles.filter(p => state.value?.previews?.some(x => x.version === selectedVersion.value && x.profile === p && x.release_check_passed && !x.busy)))
const differences = computed(() => config.value && activeConfig.value ? Object.keys(config.value).filter(k => JSON.stringify(config.value[k]) !== JSON.stringify(activeConfig.value[k])) : [])
const canPublish = computed(() => approved.value && !dirty.value && selectedVersion.value !== state.value?.active && passing.value.length === profiles.length)
const released = computed(() => selectedVersion.value === 'baseline' || state.value?.releases?.some(x => x.version === selectedVersion.value))
const workflowTitle = computed(() => config.value?.retrieval_enabled ? 'Enabled for hosted interviews' : 'Disabled for this version')
let controller = new AbortController()
const clone = value => JSON.parse(JSON.stringify(value))
const short = value => value === 'baseline' ? 'Baseline' : String(value || '').slice(0, 12)
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const call = (path, method = 'GET', body, studio = true) => api('sra-assessment', path, { method, body, signal: controller.signal, headers: { ...(studio ? { Authorization: `Bearer ${studioToken.value}` } : {}), ...(method !== 'GET' ? { 'X-CSRF-Token': csrf.value } : {}) } })
async function run(fn) {
  if (busy.value) return
  busy.value = true; error.value = ''; notice.value = ''
  try { await fn() } catch (e) { if (e.name !== 'AbortError') error.value = e.userMessage || e.message || 'Operation did not complete.' }
  finally { busy.value = false }
}
async function refresh() {
  state.value = await call('/v1/studio')
  activeConfig.value = (await call(`/v1/studio/versions/${state.value.active}`)).configuration
}
async function load(version) {
  const result = await call(`/v1/studio/versions/${version}`)
  config.value = clone(result.configuration); selectedVersion.value = version
  snapshot.value = JSON.stringify(config.value); approved.value = false
}
async function unlock() {
  await run(async () => {
    const cap = await api('sra-assessment', '/v1/capabilities', { signal: controller.signal, headers: interviewToken.value ? { Authorization: `Bearer ${interviewToken.value}` } : {} })
    csrf.value = cap.csrf_token; interviewToken.value = ''
    await refresh(); await load(state.value.active); authenticated.value = true
  })
  interviewToken.value = ''
  if (!authenticated.value) studioToken.value = ''
}
function lock() {
  if (busy.value) return
  controller.abort(); controller = new AbortController(); studioToken.value = ''; csrf.value = ''
  authenticated.value = false; state.value = null; config.value = null; activeConfig.value = null; preview.value = null
  answer.value = ''; pending.value = null; snapshot.value = ''; selectedVersion.value = 'baseline'; error.value = ''; notice.value = ''
}
onBeforeUnmount(() => { controller.abort(); studioToken.value = ''; interviewToken.value = '' })
async function selectVersion(version) {
  if (dirty.value && !window.confirm('Discard unsaved edits and load the selected version?')) return
  await run(async () => { await load(version) })
}
async function save() {
  await run(async () => {
    const result = await call('/v1/studio/drafts', 'POST', { configuration: clone(config.value), parent: selectedVersion.value })
    await refresh(); await load(result.version); notice.value = 'Immutable draft saved. Start a synthetic preview to test this exact version.'
  })
}
async function hashSource(event, row) {
  const file = event.target.files?.[0]
  if (!file) return
  await run(async () => {
    if (file.size > 20 * 1024 * 1024) throw new Error('Use an original file no larger than 20 MB to compute its digest locally.')
    const bytes = await file.arrayBuffer()
    const hash = await crypto.subtle.digest('SHA-256', bytes)
    row.source_sha256 = Array.from(new Uint8Array(hash), x => x.toString(16).padStart(2, '0')).join('')
    row.document = file.name
    if (file.type === 'text/plain' || file.name.toLowerCase().endsWith('.txt')) {
      const text = new TextDecoder().decode(bytes).trim()
      if (text.length <= 1500) row.text = text
    }
    notice.value = 'Source digest computed locally. Review and enter the exact excerpt and locator; the original file was not uploaded.'
  })
  event.target.value = ''
}
async function startPreview() {
  await run(async () => {
    if (dirty.value) throw new Error('Save the current draft first.')
    const result = await call('/v1/studio/previews', 'POST', { version: selectedVersion.value })
    preview.value = result.session; previewVersion.value = result.methodology_version; pending.value = null; answer.value = ''
    section.value = 'Testing Playground'; await refresh()
  })
}
async function openPreview(row) {
  await run(async () => {
    preview.value = (await call(`/v1/sessions/${row.session_id}`, 'GET', undefined, false)).session
    previewVersion.value = row.version; pending.value = null; answer.value = ''; section.value = 'Testing Playground'
  })
}
async function readPreview() {
  if (!preview.value) return
  preview.value = (await call(`/v1/sessions/${preview.value.id}`, 'GET', undefined, false)).session
}
async function poll(jobId) {
  for (let count = 0; count < 1800 && !controller.signal.aborted; count++) {
    const result = (await call(`/v1/jobs/${jobId}`, 'GET', undefined, false)).job
    if (['completed', 'failed', 'cancelled'].includes(result.status)) {
      await readPreview(); pending.value = null
      if (result.error) throw new Error(result.error.message || 'The model operation failed.')
      return
    }
    await sleep(1000)
  }
  throw new Error('Preview is still processing. Use Refresh preview to reconnect.')
}
async function refreshPreview() {
  await run(async () => { await readPreview(); if (preview.value?.busy_job) await poll(preview.value.busy_job); await refresh() })
}
async function perform(action, data) {
  if (!preview.value) return
  const key = JSON.stringify([preview.value.id, action, data])
  if (pending.value && pending.value.key !== key) throw new Error('An earlier request may still be pending. Refresh, then retry that exact action before sending another.')
  const body = pending.value?.body || { action, data, expected_version: preview.value.version, request_id: crypto.randomUUID() }
  pending.value = { key, body }
  let result
  try { result = await call(`/v1/sessions/${preview.value.id}/actions`, 'POST', body, false) }
  catch (e) {
    if ([400, 403, 404, 410, 415, 422].includes(e.status)) pending.value = null
    if (e.status === 409 && e.code === 'stale_action') { pending.value = null; await readPreview() }
    throw e
  }
  preview.value = result.session
  if (result.job_id || preview.value.busy_job) await poll(result.job_id || preview.value.busy_job)
  pending.value = null
  await refresh()
}
async function send() {
  const text = answer.value.trim()
  if (!text) return
  await run(async () => { await perform('chat_message', { text }); answer.value = '' })
}
async function cleaned(confirm) {
  await run(async () => { await perform(confirm ? 'confirm_cleaned' : 'discard_preview', confirm ? { preview_id: preview.value.preview.id } : {}) })
}
async function retryPending() {
  if (!pending.value) return
  await run(async () => { const { action, data } = pending.value.body; await perform(action, data); if (action === 'chat_message') answer.value = '' })
}
async function sendFeedback() {
  await run(async () => { await perform('chat_question_feedback', { question_id: feedbackQuestion.value, text: questionFeedback.value }); questionFeedback.value = ''; notice.value = 'Feedback recorded separately from readiness evidence.' })
}
async function publish(rollback = false) {
  if (!window.confirm(`${rollback ? 'Restore' : 'Publish'} ${short(selectedVersion.value)} for NEW synthetic interviews? Existing sessions are unchanged.`)) return
  await run(async () => {
    await call('/v1/studio/releases', 'POST', { version: selectedVersion.value, expected_active: state.value.active, reviewed: approved.value, rollback })
    await refresh(); approved.value = false; notice.value = 'Active synthetic methodology updated. Existing interviews remain pinned to their original versions.'
  })
}
</script>

<template>
  <main class="studio">
    <header class="studio-header"><div><p class="eyebrow">IAM-CC · FUTURE NEEDS</p><h1>Methodology Studio</h1><p>Configure, rehearse and review the research instrument.</p></div><button v-if="authenticated" type="button" :disabled="busy" @click="lock">Lock studio</button></header>
    <section v-if="!authenticated" class="panel gate">
      <h2>Authorised researchers only</h2><p>Private synthetic testing. Use the credentials supplied by your operator, never a provider API key. Real participant data must not be entered here.</p>
      <form @submit.prevent="unlock">
        <label>Interview access code (if not already authenticated)<input v-model="interviewToken" type="password" autocomplete="off" /></label>
        <label>Separate methodology studio code<input v-model="studioToken" type="password" autocomplete="off" required /></label>
        <button class="primary" :disabled="busy || !studioToken">Open Methodology Studio</button>
      </form>
    </section>
    <template v-else-if="config && state">
      <div class="toolbar"><span>Active: <strong>{{ short(state.active) }}</strong></span><span>Editing: <strong>{{ short(selectedVersion) }}</strong></span><span class="tag">{{ dirty ? 'Unsaved edits' : 'Saved configuration' }}</span><button type="button" class="primary" :disabled="busy || !dirty" @click="save">Save draft</button></div>
      <div class="workspace">
        <nav aria-label="Methodology Studio sections"><button v-for="name in sections" :key="name" type="button" :class="{ selected: section === name }" :aria-current="section === name ? 'page' : undefined" @click="section = name">{{ name }}</button></nav>
        <section class="panel content" :aria-label="section">
          <h2>{{ section }}</h2>
          <template v-if="section === sections[0]">
            <p>Define how the interviewer communicates and what it explores. Your guidance supplements the registered FN methodology; it does not change the protected response contract or official scales.</p>
            <details><summary>Read the underlying registered system prompt</summary><pre>{{ state.base_prompt }}</pre></details>
            <label v-for="key in ['general', ...profiles]" :key="key">{{ fieldLabels[key] }}<textarea v-model="config[key]" rows="6" maxlength="3000" placeholder="Add neutral methodological principles, not participant data." /><small>{{ config[key].length }}/3000 characters</small></label>
          </template>
          <template v-else-if="section === sections[1]">
            <p>Inspect the actual high-level lifecycle. The LLM determines the conversation; this diagram does not impose a sequence of questions.</p>
            <div class="workflow"><div class="flow-nodes"><template v-for="(item, i) in nodes" :key="item.id"><div v-if="i" class="arrow">{{ item.id === 'retrieval' ? '↕' : '↓' }}</div><button type="button" :class="{ selected: item.id === selectedNode }" :aria-pressed="item.id === selectedNode" @click="selectedNode = item.id">{{ item.label }}<small>{{ item.type }}</small></button></template></div><aside class="node-panel"><strong>{{ node.label }}</strong><p>{{ node.detail }}</p><template v-if="node.id === 'retrieval'"><label class="check"><input v-model="config.retrieval_enabled" type="checkbox" /> Enable hosted knowledge lookup</label><p>{{ workflowTitle }}</p></template><button v-if="node.type === 'Guidelines'" type="button" @click="section = ['evidence','assessment'].includes(node.id) ? sections[3] : sections[0]">Edit governing guidance</button></aside></div>
          </template>
          <template v-else-if="section === sections[2]">
            <p>Add reviewed, source-linked excerpts to the existing permission-aware knowledge base. Only exact excerpts are sent to the server; choosing an original file computes its hash locally. Existing registered sources remain intact.</p>
            <article v-for="(row, index) in config.passages" :key="index" class="excerpt"><div class="row"><h3>Excerpt {{ index + 1 }}</h3><button type="button" @click="config.passages.splice(index, 1)">Remove</button></div>
              <label>Original document (optional local digest calculation)<input type="file" @change="hashSource($event, row)" /></label>
              <label>Document name<input v-model="row.document" maxlength="180" /></label><label>Original SHA-256<input v-model="row.source_sha256" maxlength="64" placeholder="64 lowercase hexadecimal characters" /></label>
              <div class="two"><label>Exact locator (page / section)<input v-model="row.locator" maxlength="120" /></label><label>Source version or date<input v-model="row.version" maxlength="80" /></label><label>City (blank = general)<input v-model="row.city" maxlength="80" /></label><label>Language<input v-model="row.language" maxlength="12" /></label></div>
              <label>Exact reviewed excerpt<textarea v-model="row.text" rows="5" maxlength="1500" /></label>
              <label class="check"><input v-model="row.remote_processing_allowed" type="checkbox" /> I have explicit authorisation for private hosted processing of this excerpt.</label><small>Provider data sharing is not permitted by this studio. Source authenticity and permission must be independently reviewed.</small>
            </article>
            <button type="button" :disabled="config.passages.length >= 10" @click="config.passages.push(blankPassage())">Add reviewed excerpt</button>
          </template>
          <template v-else-if="section === sections[3]">
            <p>Evidence review and scoring are separate model operations. Supplemental guidance applies only to its selected operation. Official CRL, ORL and TRL anchors and evidence validation are not editable.</p>
            <label v-for="key in ['evidence','assessment']" :key="key">{{ fieldLabels[key] }}<textarea v-model="config[key]" rows="8" maxlength="3000" /><small>{{ config[key].length }}/3000 characters</small></label>
          </template>
          <template v-else-if="section === sections[4]">
            <p>Run a real owner-bound synthetic interview against the selected saved version using the existing SRAA model and budget controls. Use fictional answers only.</p>
            <button class="primary" type="button" :disabled="busy || dirty || !!pending || !!preview?.busy_job" @click="startPreview">Start new preview of {{ short(selectedVersion) }}</button>
            <div v-if="preview" class="preview"><div class="row"><strong>Preview: {{ short(previewVersion) }}</strong><button type="button" :disabled="busy" @click="refreshPreview">Refresh preview</button></div>
              <div class="messages" aria-live="polite"><div v-for="m in preview.chat?.messages || []" :key="m.id" :class="['message', m.role]"><small>{{ m.role === 'respondent' ? 'Fictional participant' : 'Interviewer' }}</small><p>{{ m.text }}</p></div></div>
              <div v-if="preview.chat?.suggestion" class="result"><strong>Provisional result: {{ preview.chat.suggestion.level ?? 'No level' }} · {{ preview.chat.suggestion.status }}</strong><p>{{ preview.chat.suggestion.explanation }}</p></div>
              <div v-if="preview.preview" class="result"><p>Privacy screening requires review of the cleaned text.</p><pre>{{ preview.preview.fields?.text }}</pre><button type="button" :disabled="busy" @click="cleaned(true)">Confirm cleaned text</button> <button type="button" :disabled="busy" @click="cleaned(false)">Discard</button></div>
              <form v-else-if="preview.chat?.stage !== 'ended'" @submit.prevent="send"><label>Fictional participant response<textarea v-model="answer" maxlength="1800" rows="3" /></label><button class="primary" :disabled="busy || !answer.trim() || !!pending || !!preview.busy_job">Send</button></form>
              <button v-if="pending" type="button" :disabled="busy" @click="retryPending">Retry same request safely</button>
              <details><summary>Record question-level feedback</summary><form @submit.prevent="sendFeedback"><label>Question<select v-model="feedbackQuestion"><option disabled value="">Select a question</option><option v-for="m in (preview.chat?.messages || []).filter(m => m.question_feedback_eligible)" :key="m.id" :value="m.id">{{ m.text.slice(0, 110) }}</option></select></label><label>Feedback<textarea v-model="questionFeedback" maxlength="1200" rows="3" /></label><button :disabled="busy || !feedbackQuestion || !questionFeedback.trim()">Save feedback</button></form></details>
            </div>
          </template>
          <template v-else-if="section === sections[5]">
            <p>Retained synthetic previews belonging to this browser only. These diagnostics are not population-level evidence, scientific validation or access to other participants’ records.</p>
            <button type="button" :disabled="busy" @click="run(refresh)">Refresh evaluation</button>
            <div v-if="!state.previews.length" class="result">No retained previews. Start a fictional interview in Testing Playground.</div>
            <article v-for="row in state.previews" :key="row.session_id" class="result"><div class="row"><strong>{{ short(row.version) }} · {{ row.profile || 'Profile unset' }}</strong><button type="button" :disabled="busy" @click="openPreview(row)">Open interview</button></div><p>{{ row.stage }} · {{ row.scoring_outcome }} · Level {{ row.level ?? '—' }}</p><div class="metrics"><span>Raw responses <b>{{ row.raw_responses }}</b></span><span>Eligible <b>{{ row.eligible_responses }}</b></span><span>Accepted evidence <b>{{ row.accepted_evidence }}</b></span><span>Feedback <b>{{ row.question_feedback_count }}</b></span></div><p>{{ row.release_check_passed ? 'Completed release-check preview' : 'Not yet a completed release-check preview' }}</p></article>
          </template>
          <template v-else-if="section === sections[6]">
            <p>Drafts are immutable. Publish only after reviewing a completed synthetic preview of this exact version for each profile. Publication applies to new synthetic interviews, never ongoing or real participant sessions.</p>
            <label>Load version<select :value="selectedVersion" @change="selectVersion($event.target.value)"><option value="baseline">Baseline</option><option v-for="v in state.versions" :key="v.id" :value="v.id" :disabled="!v.compatible">{{ short(v.id) }} · {{ v.created }}{{ v.compatible ? '' : ' · incompatible base' }}</option></select></label>
            <p><strong>Differences from active version:</strong> {{ differences.length ? differences.join(', ') : 'None' }}</p>
            <div class="result"><strong>Release checks for {{ short(selectedVersion) }}</strong><p v-for="p in profiles" :key="p">{{ passing.includes(p) ? '✓' : '—' }} {{ p }}</p><label class="check"><input v-model="approved" type="checkbox" /> I have reviewed these methodological changes and their synthetic outcomes (or confirm restoration of a previous approved version).</label><button class="primary" type="button" :disabled="busy || !canPublish" @click="publish(false)">Publish new version</button> <button type="button" :disabled="busy || dirty || !approved || !released || selectedVersion === state.active" @click="publish(true)">Restore released version</button></div>
            <h3>Release history</h3><p v-if="!state.releases.length">No releases yet.</p><div v-for="(r, i) in state.releases" :key="i" class="history">{{ r.kind }} · {{ short(r.previous) }} → {{ short(r.version) }}<small>{{ r.created }}</small></div>
          </template>
        </section>
      </div>
    </template>
    <p v-if="busy" role="status" class="status">Request in progress…</p><p v-if="notice" role="status" class="status">{{ notice }}</p><p v-if="error" role="alert" class="error">{{ error }}</p>
  </main>
</template>

<style scoped>
.studio{max-width:1180px;margin:1.5rem auto;padding:0 1rem 2rem;color:inherit;font-size:1rem}.studio-header,.toolbar,.row{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}.studio-header h1{font-size:clamp(1.7rem,3vw,2.4rem);margin:.2rem 0}.eyebrow{font-size:.76rem;letter-spacing:.14em;font-weight:700;color:#346579}.studio p{line-height:1.55}.toolbar{border-block:1px solid #cbd5da;padding:.85rem 0;margin:1rem 0}.tag,small{font-size:.8rem;color:#52636b}.workspace{display:grid;grid-template-columns:235px minmax(0,1fr);gap:1.25rem}.workspace nav{display:grid;align-content:start;gap:.45rem}.workspace nav button{text-align:left}.panel{padding:1.3rem;border:1px solid #cbd5da;border-radius:12px;background:#fff;color:#152f3a;min-width:0}.gate{max-width:600px;margin:2rem auto}.content h2{margin:0 0 .8rem}.content h3{margin:1rem 0 .4rem}.studio label{display:grid;gap:.4rem;font-weight:600;margin:1rem 0}.studio input:not([type=checkbox]),.studio select,.studio textarea{display:block;width:100%;box-sizing:border-box;border:1px solid #9aafb8;border-radius:6px;padding:.65rem;font:inherit;color:#152f3a;background:#fff}.studio textarea{resize:vertical;min-height:75px}.studio button{border:1px solid #9aafb8;border-radius:7px;min-height:42px;padding:.65rem .9rem;background:#fff;color:#183d4b;cursor:pointer;font:inherit;font-weight:600}.studio button:hover:not(:disabled),.studio button.selected{background:#e8f3f5;border-color:#1d6b7b}.studio button.primary{background:#1b596b;color:white;border-color:#1b596b}.studio button:disabled{opacity:.5;cursor:not-allowed}.studio button:focus-visible,.studio input:focus-visible,.studio textarea:focus-visible{outline:2px solid #287d91;outline-offset:2px}.studio label.check{display:flex;align-items:flex-start;gap:.6rem;font-weight:500}.studio input[type=checkbox]{width:1.2rem;height:1.2rem;flex:none}.studio pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:350px;overflow:auto;background:#f4f7f8;padding:.8rem}.studio details{padding:.75rem 0}.studio summary{cursor:pointer;font-weight:600}.workflow{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:1rem}.flow-nodes button{width:100%;display:grid;gap:.2rem}.arrow{text-align:center;color:#506970;line-height:1.5}.node-panel,.excerpt,.result,.preview{border:1px solid #cbd5da;border-radius:8px;padding:1rem;margin:1rem 0;background:#f8fbfb}.node-panel{align-self:start;margin:0}.two,.metrics{display:grid;grid-template-columns:1fr 1fr;gap:.6rem}.metrics span{border-left:3px solid #a9c5cc;padding:.4rem .6rem}.metrics b{display:block;font-size:1.25rem}.messages{display:grid;gap:.6rem;max-height:440px;overflow:auto;padding:.6rem 0}.message{border:1px solid #d5e0e3;border-radius:7px;padding:.65rem;background:#fff;white-space:pre-wrap;overflow-wrap:anywhere}.message.respondent{background:#eaf3f6;margin-left:10%}.message p{margin:.25rem 0}.history{border-bottom:1px solid #cbd5da;padding:.6rem 0}.history small{display:block}.status,.error{padding:.8rem 1rem;border-radius:7px;background:#e8f3f5;color:#173c48;position:sticky;bottom:0}.error{background:#fae9e9;color:#842326}.studio small{font-weight:400}.studio .row h3{margin:0}@media(max-width:760px){.workspace,.workflow{grid-template-columns:1fr}.workspace nav{grid-template-columns:repeat(2,minmax(0,1fr))}.two{grid-template-columns:1fr}.panel{padding:1rem}}
</style>
