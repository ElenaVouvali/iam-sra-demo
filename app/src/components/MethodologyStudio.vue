<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { api } from '@/api'

const sections = ['General Interview Guidelines', 'Interview Workflow', 'Knowledge Base', 'Assessment Methodology', 'Testing', 'Evaluation & Feedback', 'Version Management']
const sectionGroups = [{ name: 'Design', items: sections.slice(0, 4) }, { name: 'Test', items: sections.slice(4, 6) }, { name: 'Manage', items: sections.slice(6) }]
const profiles = ['citizen', 'organisational', 'technical']
const fieldLabels = { general: 'Cross-cutting conversational principles', citizen: 'Citizen conversational principles', organisational: 'Organisational conversational principles', technical: 'Technical conversational principles', evidence: 'Evidence interpretation', assessment: 'Readiness assessment' }
const blankPassage = () => ({ document: '', source_sha256: '', locator: '', version: '', text: '', city: '', language: 'en', remote_processing_allowed: false })
const section = ref(sections[0])
const selectedRoadmap = ref('citizen'), selectedMethodStage = ref('context'), draggedStage = ref(null)
const roadmap = computed(() => config.value?.roadmaps?.[selectedRoadmap.value])
const methodStages = computed(() => roadmap.value?.stages || [])
const methodStage = computed(() => methodStages.value.find(x => x.id === selectedMethodStage.value) || methodStages.value[0])
const previewRoadmap = computed(() => [...(preview.value?.chat?.messages || [])].reverse().find(m => m.methodology_context)?.methodology_context || null)
const interviewToken = ref(''), studioToken = ref(''), csrf = ref(''), authenticated = ref(false)
const busy = ref(false), error = ref(''), notice = ref(''), state = ref(null), config = ref(null), activeConfig = ref(null), selectedVersion = ref('baseline'), snapshot = ref(''), approved = ref(false)
const preview = ref(null), previewVersion = ref(''), answer = ref(''), questionFeedback = ref(''), feedbackQuestion = ref(''), pending = ref(null)
const previewContext = ref(null)
const intendedProfile = ref('citizen')
const dirty = computed(() => config.value && JSON.stringify(config.value) !== snapshot.value)
const passing = computed(() => profiles.filter(p => state.value?.previews?.some(x => x.version === selectedVersion.value && x.profile === p && x.release_check_passed && !x.busy)))
const differences = computed(() => config.value && activeConfig.value ? Object.keys(config.value).filter(k => JSON.stringify(config.value[k]) !== JSON.stringify(activeConfig.value[k])) : [])
const canPublish = computed(() => approved.value && !dirty.value && selectedVersion.value !== state.value?.active && passing.value.length === profiles.length)
const released = computed(() => selectedVersion.value === 'baseline' || state.value?.releases?.some(x => x.version === selectedVersion.value))
const workflowTitle = computed(() => config.value?.retrieval_enabled ? 'Available to eligible hosted interviews when source permissions allow' : 'Off in this saved version')
const roadmapLabels = { citizen: 'Citizen', organisational: 'Organisational', technical: 'Technical' }
const profileLabel = value => ({ citizen: 'Citizen', organisational: 'Organisational', technical: 'Technical' }[value] || 'Not yet established')
const providerLabel = value => ({ mock: 'Mock scripted responses', local: 'Local model', openai: 'Hosted OpenAI model', anthropic: 'Hosted Anthropic model' }[value] || 'Provider not yet identified')
const sourceLabel = document => document === 'SRAA Citizen interview example 20min.pdf' ? 'Registered FN citizen example A'
  : document === 'SRAA Citizen interview example 35min.pdf' ? 'Registered FN citizen example B' : document
const roadmapStatusLabel = value => ({ applied: 'Saved profile guidance applied', withheld: 'Registered guidance used (edited guidance withheld by permission setting)', baseline: 'Registered baseline guidance used', waiting_for_profile_selection: 'Waiting for participant profile' }[value] || 'Roadmap status not yet available')
let controller = new AbortController()
const clone = value => JSON.parse(JSON.stringify(value))
const short = value => value === 'baseline' ? 'Baseline' : String(value || '').slice(0, 12)
const versionName = value => {
  if (value === 'baseline') return 'Registered baseline'
  const row = state.value?.versions?.find(item => item.id === value)
  if (!row) return `Saved version ${short(value)}`
  const when = new Date(row.created).toLocaleString()
  return `${value === state.value?.active ? 'Active version' : 'Saved draft'} · ${when}`
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const lines = values => (values || []).join('\n')
function setLines(target, key, event) { target[key] = event.target.value.split('\n').map(x => x.trim()).filter(Boolean) }
function moveMethodStage(index, delta) {
  const stages = methodStages.value, next = index + delta
  if (next < 1 || next >= stages.length || index === 0) return
  const [row] = stages.splice(index, 1); stages.splice(next, 0, row); selectedMethodStage.value = row.id
}
function reorderMethodStage(from, to) {
  const stages = methodStages.value
  if (from === null || from === to || from < 0 || from >= stages.length || to < 1 || to >= stages.length || from === 0) return
  const [row] = stages.splice(from, 1); stages.splice(to, 0, row); selectedMethodStage.value = row.id
}
function addMethodStage() {
  const stages = methodStages.value
  let id = `proposed_stage_${stages.length + 1}`; let n = 1
  while (stages.some(x => x.id === id)) id = `proposed_stage_${stages.length + (++n)}`
  const row = { id, name: 'Proposed methodological stage', purpose: '', objectives: [], indicative_questions: [],
    conditional_probes: [], topics: [], progression_guidance: '', safeguards: [], readiness_anchors: [],
    source: { document: 'FN researcher proposal', sha256: '', locator: 'Versioned draft; not part of the registered examples', origin: 'proposed_refinement' }, source_references: [], proposed: true }
  stages.push(row); selectedMethodStage.value = id
}
function removeMethodStage(index) {
  if (index === 0) return
  const [removed] = methodStages.value.splice(index, 1)
  selectedMethodStage.value = methodStages.value[Math.max(0, index - 1)]?.id || 'context'
  if (!removed.proposed) notice.value = 'The registered stage is removed only from this draft. Its source example remains unchanged.'
}
function methodStageOrigin(stage) {
  if (stage.proposed) return state.value?.releases?.some(x => x.version === selectedVersion.value) ? 'Published FN refinement' : 'Proposed FN refinement'
  const original = state.value?.base_roadmaps?.[selectedRoadmap.value]?.stages?.find(x => x.id === stage.id)
  const originalIndex = state.value?.base_roadmaps?.[selectedRoadmap.value]?.stages?.findIndex(x => x.id === stage.id)
  const fields = ['name', 'purpose', 'objectives', 'indicative_questions', 'conditional_probes', 'topics', 'progression_guidance', 'safeguards']
  const changed = !original || originalIndex !== methodStages.value.findIndex(x => x.id === stage.id) || fields.some(key => JSON.stringify(stage[key]) !== JSON.stringify(original[key]))
  if (!changed) return 'Registered FN example'
  return state.value?.releases?.some(x => x.version === selectedVersion.value) ? 'Published FN refinement' : 'Draft FN refinement'
}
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
    await refresh(); await load(result.version); notice.value = 'Saved as an immutable draft. Start an interview to test this version.'
  })
}
async function saveAndTest() {
  if (dirty.value) await save()
  if (error.value) return
  section.value = 'Testing'
  await startPreview()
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
    const result = await call('/v1/studio/previews', 'POST', { version: selectedVersion.value, profile: intendedProfile.value })
    preview.value = result.session; previewVersion.value = result.methodology_version; previewContext.value = result.preview_context; pending.value = null; answer.value = ''
    section.value = 'Testing'; await refresh()
  })
}
async function openPreview(row) {
  await run(async () => {
    preview.value = (await call(`/v1/sessions/${row.session_id}`, 'GET', undefined, false)).session
    previewVersion.value = row.version; previewContext.value = { ...row, roadmap_application: row.roadmap?.roadmap_application || 'waiting_for_profile_selection' }; pending.value = null; answer.value = ''; section.value = 'Testing'
  })
}
async function readPreview() {
  if (!preview.value) return
  preview.value = (await call(`/v1/sessions/${preview.value.id}`, 'GET', undefined, false)).session
  if (previewContext.value && preview.value.chat) previewContext.value = { ...previewContext.value, actual_profile: preview.value.chat.profile, interview_policy: preview.value.chat.inference_configuration?.studio_unified_citizen ? 'unified_adaptive' : previewContext.value.interview_policy }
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
async function saveCopy() {
  if (!preview.value) return
  await run(async () => {
    const response = await api('sra-assessment', `/v1/sessions/${preview.value.id}/export`, { raw: true, signal: controller.signal })
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a'); link.href = url; link.download = 'sraa-interview.jsonl'; link.click()
    URL.revokeObjectURL(url); notice.value = 'A screened copy was downloaded to this device.'
  })
}
async function withdraw() {
  if (!preview.value || !window.confirm('Withdraw and delete this interview from the server? This cannot be undone.')) return
  await run(async () => {
    await api('sra-assessment', `/v1/sessions/${preview.value.id}`, { method: 'DELETE', raw: true, signal: controller.signal,
      headers: { 'X-Session-Version': String(preview.value.version) } })
    preview.value = null; previewContext.value = null; pending.value = null; await refresh()
    notice.value = 'This interview was withdrawn and deleted from the server.'
  })
}
async function retryPending() {
  if (!pending.value) return
  await run(async () => { const { action, data } = pending.value.body; await perform(action, data); if (action === 'chat_message') answer.value = '' })
}
async function sendFeedback() {
  await run(async () => { await perform('chat_question_feedback', { question_id: feedbackQuestion.value, text: questionFeedback.value }); questionFeedback.value = ''; notice.value = 'Feedback recorded separately from readiness evidence.' })
}
async function publish(rollback = false) {
  if (!window.confirm(`${rollback ? 'Restore' : 'Publish'} ${short(selectedVersion.value)} for new eligible interviews? Existing sessions are unchanged.`)) return
  await run(async () => {
    await call('/v1/studio/releases', 'POST', { version: selectedVersion.value, expected_active: state.value.active, reviewed: approved.value, rollback })
    await refresh(); approved.value = false; notice.value = 'Active synthetic methodology updated. Existing interviews remain pinned to their original versions.'
  })
}
</script>

<template>
  <main class="studio">
    <header class="studio-header"><div><p class="eyebrow">IAM-CC · FUTURE NEEDS</p><h1>Methodology Studio</h1><p>Configure, test and review the research instrument.</p></div><button v-if="authenticated" type="button" :disabled="busy" @click="lock">Lock studio</button></header>
    <section v-if="!authenticated" class="panel gate">
      <h2>Authorised researchers only</h2><p>Private synthetic testing. Use the credentials supplied by your operator, never a provider API key. Real participant data must not be entered here.</p>
      <form @submit.prevent="unlock">
        <label>Interview access code (if not already authenticated)<input v-model="interviewToken" type="password" autocomplete="off" /></label>
        <label>Separate methodology studio code<input v-model="studioToken" type="password" autocomplete="off" required /></label>
        <button class="primary" :disabled="busy || !studioToken">Open Methodology Studio</button>
      </form>
    </section>
    <template v-else-if="config && state">
      <div class="toolbar"><span>Active: <strong>{{ versionName(state.active) }}</strong><small>{{ short(state.active) }}</small></span><span>Editing: <strong>{{ versionName(selectedVersion) }}</strong><small>{{ short(selectedVersion) }}</small></span><span class="tag">{{ dirty ? 'Unsaved changes' : 'Saved version' }}</span><div><button type="button" :disabled="busy || !dirty" @click="save">Save draft</button> <button type="button" class="primary" :disabled="busy || !!pending || !!preview?.busy_job" @click="saveAndTest">Save &amp; Test</button></div></div>
      <div class="workspace">
        <nav aria-label="Methodology Studio sections"><div v-for="group in sectionGroups" :key="group.name" class="section-group"><h3>{{ group.name }}</h3><button v-for="name in group.items" :key="name" type="button" :class="{ selected: section === name }" :aria-current="section === name ? 'page' : undefined" @click="section = name">{{ name }}</button></div></nav>
        <section class="panel content" :aria-label="section">
          <h2>{{ section }}</h2>
          <template v-if="section === sections[0]">
            <p>Define cross-cutting and profile-specific conversational behaviour. Stage objectives, conditional probes and contextual topics live in the Profile-specific Interview Roadmap. These principles do not change the protected response contract or official scales.</p>
            <label v-for="key in ['general', ...profiles]" :key="key">{{ fieldLabels[key] }}<textarea v-model="config[key]" rows="6" maxlength="3000" placeholder="Add neutral methodological principles, not participant data." /><small>{{ config[key].length }}/3000 characters</small></label>
          </template>
          <template v-else-if="section === sections[1]">
            <p>These three FN-derived profile roadmaps guide adaptive exploration. Stages describe capabilities to explore, topics offer context, and readiness anchors remain the registered assessment criteria. The model may revisit, combine or omit stages; no block is a question schedule or completion gate.</p>
              <label>Profile-specific roadmap<select v-model="selectedRoadmap" @change="selectedMethodStage = 'context'"><option v-for="(label, key) in roadmapLabels" :key="key" :value="key">{{ label }}</option></select></label>
              <p v-if="selectedRoadmap === 'citizen'">The same adaptive Citizen methodology applies to every interview. The interviewer follows the participant’s knowledge, priorities, experience, evidence and willingness to continue.</p>
              <label class="check"><input v-model="config.roadmap_processing_approvals[selectedRoadmap]" type="checkbox" /> I have separately confirmed that this profile’s source-derived and edited methodological text is authorised for hosted processing.</label><p v-if="!config.roadmap_processing_approvals[selectedRoadmap]">Non-mock inference receives the registered guide for this profile. Mock testing can inspect the edited roadmap. This approval does not change provider data-sharing settings.</p>
              <p><strong>Scientific progression:</strong> indicative stages describe capabilities to explore. Topics are contextual probes. Readiness anchors remain the registered assessment criteria. Stage consideration alone never demonstrates an anchor.</p>
              <div class="roadmap"><nav class="roadmap-stages flowchart" aria-label="Methodological roadmap flowchart"><template v-for="(stage, index) in methodStages" :key="stage.id"><div v-if="index" class="connector" aria-hidden="true"><span></span><b>↓</b></div><div class="roadmap-stage-row" draggable="true" @dragstart="draggedStage = index" @dragend="draggedStage = null" @dragover.prevent @drop.prevent="reorderMethodStage(draggedStage, index)"><button type="button" :class="{ selected: stage.id === methodStage?.id }" :aria-pressed="stage.id === methodStage?.id" @click="selectedMethodStage = stage.id"><b>{{ index + 1 }}. {{ stage.name || stage.id }}</b><small>{{ methodStageOrigin(stage) }} · {{ stage.source.locator }}</small></button><span class="stage-actions"><button type="button" :disabled="index === 0" :aria-label="`Move ${stage.name} earlier`" @click="moveMethodStage(index, -1)">↑</button><button type="button" :disabled="index === methodStages.length - 1" :aria-label="`Move ${stage.name} later`" @click="moveMethodStage(index, 1)">↓</button><button type="button" :disabled="index === 0" :aria-label="`Remove ${stage.name} from draft`" @click="removeMethodStage(index)">×</button></span></div></template><button type="button" @click="addMethodStage">Propose a stage</button></nav>
                <article v-if="methodStage" class="node-panel roadmap-editor"><h3>{{ methodStage.name }} <small v-if="methodStage.proposed">Draft proposal</small></h3>
                  <label>Stage name<input v-model="methodStage.name" maxlength="180" /></label><label>Purpose<textarea v-model="methodStage.purpose" rows="3" maxlength="1200" /></label>
                  <label>Exploration objectives (one per line)<textarea :value="lines(methodStage.objectives)" rows="4" @input="setLines(methodStage, 'objectives', $event)" /></label>
                  <h4>Indicative questions</h4><p>Examples and conditional probes, not a required sequence.</p>
                  <div v-for="(question, qindex) in methodStage.indicative_questions" :key="question.id" class="question-edit"><label>Indicative question<textarea v-model="question.text" rows="2" maxlength="1200" /></label><label class="check"><input v-model="question.optional" type="checkbox" /> Optional exploration</label><details><summary>Question conditions and provenance</summary><label>Condition to use it<input v-model="question.when" maxlength="1200" /></label><label>Optional introduction<textarea v-model="question.preface" rows="2" maxlength="1200" /></label><label>Progression note<input v-model="question.advance_when" maxlength="1200" /></label><label>Conditional explanation or probe<textarea v-model="question.explanation" rows="2" maxlength="1200" /></label><label>Response guidance<input v-model="question.response_type" maxlength="1200" /></label><small>Source locator: {{ question.source_locator }}</small></details><button type="button" @click="methodStage.indicative_questions.splice(qindex, 1)">Remove example</button></div>
                  <button type="button" @click="methodStage.indicative_questions.push({ id: `${methodStage.id}_proposal_${methodStage.indicative_questions.length + 1}`, text: '', when: '', source_locator: methodStage.proposed ? 'FN researcher proposal' : methodStage.source.locator, response_type: 'open', preface: '', advance_when: '', explanation: '', optional: true })">Add indicative question</button>
                  <details><summary>Additional methodological guidance and source records</summary>
                    <label>Conditional probes (one per line)<textarea :value="lines(methodStage.conditional_probes)" rows="3" @input="setLines(methodStage, 'conditional_probes', $event)" /></label>
                    <label>Relevant topics (one per line)<textarea :value="lines(methodStage.topics)" rows="4" @input="setLines(methodStage, 'topics', $event)" /></label>
                    <label>Progression guidance<textarea v-model="methodStage.progression_guidance" rows="4" maxlength="1800" /></label>
                    <label>Participant safeguards (one per line)<textarea :value="lines(methodStage.safeguards)" rows="3" @input="setLines(methodStage, 'safeguards', $event)" /></label>
                    <div class="source-note"><strong>Registered assessment links</strong><p v-if="!methodStage.readiness_anchors.length">No stage-specific mapping is registered. Readiness is assessed separately against the official scale.</p><p v-for="anchor in methodStage.readiness_anchors" :key="anchor">{{ anchor }}</p></div>
                    <div class="source-note"><strong>Source provenance</strong><p>{{ sourceLabel(methodStage.source.document) }} · SHA-256 {{ methodStage.source.sha256 || 'not applicable to proposed changes' }} · {{ methodStage.source.locator }}</p><small>{{ methodStage.source.origin }}</small><p v-for="source in methodStage.source_references" :key="source.document + source.locator">{{ sourceLabel(source.document) }} · {{ source.locator }} · {{ source.sha256 }}</p></div>
                  </details>
                </article></div>
          </template>
          <template v-else-if="section === sections[2]">
            <label class="check"><input v-model="config.retrieval_enabled" type="checkbox" /> Enable authorised knowledge retrieval for eligible hosted interviews</label><p>{{ workflowTitle }}. Source permissions and provider data-sharing controls still apply.</p>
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
            <p>Evidence review and scoring are separate model operations. Supplemental guidance applies only to its selected operation. Registered assessment anchors and evidence validation are not editable.</p>
            <p><strong>Citizen scale provenance:</strong> The two registered FN citizen examples use different wording for several CRL levels. Every new Studio citizen interview uses the unchanged nine-level wording from registered source B as its common provisional scoring basis, pending FN methodological review. The scale texts are not merged or rewritten.</p>
            <label v-for="key in ['evidence','assessment']" :key="key">{{ fieldLabels[key] }}<textarea v-model="config[key]" rows="8" maxlength="3000" /><small>{{ config[key].length }}/3000 characters</small></label>
          </template>
          <template v-else-if="section === sections[4]">
            <p>Use fictional scenarios only; do not enter real participant information. The interview follows the existing SRAA conversation and assessment lifecycle. Mock responses do not establish hosted-model quality.</p>
            <label>Participant perspective<select v-model="intendedProfile"><option value="citizen">Citizen</option><option value="organisational">Organisational</option><option value="technical">Technical</option></select></label>
            <button class="primary" type="button" :disabled="busy || dirty || !!pending || !!preview?.busy_job" @click="startPreview">Start interview: {{ versionName(selectedVersion) }}</button><small v-if="dirty">Save changes before starting an interview.</small>
            <div v-if="preview" class="preview"><div class="row"><strong>{{ versionName(previewVersion) }} · {{ short(previewVersion) }}</strong><button type="button" :disabled="busy" @click="refreshPreview">Refresh interview</button></div>
              <p><strong>Methodology version:</strong> {{ versionName(previewContext?.version || previewVersion) }}. <strong>Intended profile:</strong> {{ profileLabel(previewContext?.intended_profile) }}. <strong>Established profile:</strong> {{ profileLabel(preview.chat?.profile) }}.</p><p><strong>Methodological guide:</strong> {{ profileLabel(previewRoadmap?.roadmap_id) }} · {{ roadmapStatusLabel(previewRoadmap?.roadmap_application || previewContext?.roadmap_application || 'waiting_for_profile_selection') }}</p><p><strong>Provider:</strong> {{ providerLabel(previewContext?.provider_mode) }}. <strong>Assessment:</strong> {{ preview.chat?.suggestion?.scoring_outcome || preview.chat?.stage || 'Not run' }}</p>
              <div class="messages" aria-live="polite"><div v-for="m in preview.chat?.messages || []" :key="m.id" :class="['message', m.role]"><small>{{ m.role === 'respondent' ? 'Participant' : 'Interviewer' }}</small><p>{{ m.text }}</p></div></div>
              <div v-if="preview.chat?.suggestion" class="result"><strong>Provisional result: {{ preview.chat.suggestion.level ?? 'No level' }} · {{ preview.chat.suggestion.status }}</strong><p>{{ preview.chat.suggestion.explanation }}</p></div>
              <div v-if="preview.preview" class="result"><p>Privacy screening requires review of the cleaned text.</p><pre>{{ preview.preview.fields?.text }}</pre><button type="button" :disabled="busy" @click="cleaned(true)">Confirm cleaned text</button> <button type="button" :disabled="busy" @click="cleaned(false)">Discard</button></div>
              <form v-else-if="preview.chat?.stage !== 'ended'" @submit.prevent="send"><label>Your response<textarea v-model="answer" maxlength="1800" rows="3" /></label><button class="primary" :disabled="busy || !answer.trim() || !!pending || !!preview.busy_job">Send</button></form>
              <button v-if="pending" type="button" :disabled="busy" @click="retryPending">Retry same request safely</button>
              <details><summary>Conversation options</summary><p>You may ask for clarification, skip, pause, finish or withdraw. Privacy screening remains active.</p><button type="button" :disabled="busy || !!pending || !!preview.busy_job" @click="saveCopy">Download a copy</button> <button type="button" :disabled="busy || !!preview.busy_job" @click="withdraw">Withdraw and delete</button></details>
              <details><summary>Record question-level feedback</summary><form @submit.prevent="sendFeedback"><label>Question<select v-model="feedbackQuestion"><option disabled value="">Select a question</option><option v-for="m in (preview.chat?.messages || []).filter(m => m.question_feedback_eligible)" :key="m.id" :value="m.id">{{ m.text.slice(0, 110) }}</option></select></label><label>Feedback<textarea v-model="questionFeedback" maxlength="1200" rows="3" /></label><button :disabled="busy || !feedbackQuestion || !questionFeedback.trim()">Save feedback</button></form></details>
            </div>
          </template>
          <template v-else-if="section === sections[5]">
            <p>Saved interviews available to this browser only. These records support methodological review; they are not population-level evidence or scientific validation.</p>
            <button type="button" :disabled="busy" @click="run(refresh)">Refresh evaluation</button>
            <div v-if="!state.previews.length" class="result">No saved interviews. Start an interview in Testing.</div>
            <article v-for="row in state.previews" :key="row.session_id" class="result"><div class="row"><strong>{{ versionName(row.version) }} · {{ short(row.version) }} · {{ profileLabel(row.profile) }}</strong><button type="button" :disabled="busy" @click="openPreview(row)">Open interview</button></div><p>{{ row.stage }} · {{ row.scoring_outcome }} · Level {{ row.level ?? '—' }}</p><div class="metrics"><span>Raw responses <b>{{ row.raw_responses }}</b></span><span>Eligible <b>{{ row.eligible_responses }}</b></span><span>Accepted evidence <b>{{ row.accepted_evidence }}</b></span><span>Feedback <b>{{ row.question_feedback_count }}</b></span></div><details v-if="row.methodological_coverage"><summary>Coverage against this interview’s saved roadmap ({{ row.methodological_coverage.stages.length }} stages)</summary><p>{{ row.methodological_coverage.basis }} Unexamined aspects do not imply low readiness.</p><div v-for="stage in row.methodological_coverage.stages" :key="stage.id" class="coverage-stage"><strong>{{ stage.name }}</strong> · {{ stage.status }}<p>{{ stage.coverage_basis }}</p><p v-if="stage.explored_capabilities.length">Registered capabilities explored: {{ stage.explored_capabilities.join(', ') }}</p><p v-if="stage.grounded_evidence_ids.length">Supporting reviewed answer references: {{ stage.grounded_evidence_ids.join(', ') }}</p><p v-if="stage.unexamined_aspects.length">Not mapped or not explored: {{ stage.unexamined_aspects.join(', ') }}</p></div><p>Unresolved readiness boundaries: {{ row.methodological_coverage.unresolved_readiness_boundaries.join('; ') || 'None recorded' }}</p></details><p>{{ row.release_check_passed ? 'Completed release-check preview' : 'Not yet a completed release-check preview' }}</p></article>
          </template>
          <template v-else-if="section === sections[6]">
            <p>Drafts are immutable. Publish only after reviewing a completed interview of this exact version for each profile. Publication applies to new eligible interviews; existing sessions remain pinned to their original versions.</p>
            <label>Load version<select :value="selectedVersion" @change="selectVersion($event.target.value)"><option value="baseline">Registered baseline</option><option v-for="v in state.versions" :key="v.id" :value="v.id" :disabled="!v.compatible">{{ versionName(v.id) }} · {{ short(v.id) }}{{ v.compatible ? '' : ' · needs base review' }}</option></select></label>
            <p><strong>Differences from active version:</strong> {{ differences.length ? differences.join(', ') : 'None' }}</p>
            <div class="result"><strong>Release checks for {{ short(selectedVersion) }}</strong><p v-for="p in profiles" :key="p">{{ passing.includes(p) ? '✓' : '—' }} {{ profileLabel(p) }}</p><label class="check"><input v-model="approved" type="checkbox" /> I have reviewed these methodological changes and their synthetic outcomes (or confirm restoration of a previous approved version).</label><button class="primary" type="button" :disabled="busy || !canPublish" @click="publish(false)">Publish new version</button> <button type="button" :disabled="busy || dirty || !approved || !released || selectedVersion === state.active" @click="publish(true)">Restore released version</button></div>
            <h3>Release history</h3><p v-if="!state.releases.length">No releases yet.</p><div v-for="(r, i) in state.releases" :key="i" class="history">{{ r.kind }} · {{ versionName(r.previous) }} ({{ short(r.previous) }}) → {{ versionName(r.version) }} ({{ short(r.version) }})<small>{{ r.created }}</small></div>
          </template>
        </section>
      </div>
    </template>
    <p v-if="busy" role="status" class="status">Request in progress…</p><p v-if="notice" role="status" class="status">{{ notice }}</p><p v-if="error" role="alert" class="error">{{ error }}</p>
  </main>
</template>

<style scoped>
.studio{max-width:1180px;margin:1.5rem auto;padding:0 1rem 2rem;color:inherit;font-size:1rem}.studio-header,.toolbar,.row{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}.studio-header h1{font-size:clamp(1.7rem,3vw,2.4rem);margin:.2rem 0}.eyebrow{font-size:.76rem;letter-spacing:.14em;font-weight:700;color:#346579}.studio p{line-height:1.55}.toolbar{border-block:1px solid #cbd5da;padding:.85rem 0;margin:1rem 0}.tag,small{font-size:.8rem;color:#52636b}.workspace{display:grid;grid-template-columns:235px minmax(0,1fr);gap:1.25rem}.workspace nav{display:grid;align-content:start;gap:.45rem}.workspace nav button{text-align:left}.panel{padding:1.3rem;border:1px solid #cbd5da;border-radius:12px;background:#fff;color:#152f3a;min-width:0}.gate{max-width:600px;margin:2rem auto}.content h2{margin:0 0 .8rem}.content h3{margin:1rem 0 .4rem}.studio label{display:grid;gap:.4rem;font-weight:600;margin:1rem 0}.studio input:not([type=checkbox]),.studio select,.studio textarea{display:block;width:100%;box-sizing:border-box;border:1px solid #9aafb8;border-radius:6px;padding:.65rem;font:inherit;color:#152f3a;background:#fff}.studio textarea{resize:vertical;min-height:75px}.studio button{border:1px solid #9aafb8;border-radius:7px;min-height:42px;padding:.65rem .9rem;background:#fff;color:#183d4b;cursor:pointer;font:inherit;font-weight:600}.studio button:hover:not(:disabled),.studio button.selected{background:#e8f3f5;border-color:#1d6b7b}.studio button.primary{background:#1b596b;color:white;border-color:#1b596b}.studio button:disabled{opacity:.5;cursor:not-allowed}.studio button:focus-visible,.studio input:focus-visible,.studio textarea:focus-visible{outline:2px solid #287d91;outline-offset:2px}.studio label.check{display:flex;align-items:flex-start;gap:.6rem;font-weight:500}.studio input[type=checkbox]{width:1.2rem;height:1.2rem;flex:none}.studio pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:350px;overflow:auto;background:#f4f7f8;padding:.8rem}.studio details{padding:.75rem 0}.studio summary{cursor:pointer;font-weight:600}node-panel,.excerpt,.result,.preview{border:1px solid #cbd5da;border-radius:8px;padding:1rem;margin:1rem 0;background:#f8fbfb}.node-panel{align-self:start;margin:0}.two,.metrics{display:grid;grid-template-columns:1fr 1fr;gap:.6rem}.metrics span{border-left:3px solid #a9c5cc;padding:.4rem .6rem}.metrics b{display:block;font-size:1.25rem}.messages{display:grid;gap:.6rem;max-height:440px;overflow:auto;padding:.6rem 0}.message{border:1px solid #d5e0e3;border-radius:7px;padding:.65rem;background:#fff;white-space:pre-wrap;overflow-wrap:anywhere}.message.respondent{background:#eaf3f6;margin-left:10%}.message p{margin:.25rem 0}.history{border-bottom:1px solid #cbd5da;padding:.6rem 0}.history small{display:block}.status,.error{padding:.8rem 1rem;border-radius:7px;background:#e8f3f5;color:#173c48;position:sticky;bottom:0}.error{background:#fae9e9;color:#842326}.studio small{font-weight:400}.studio .row h3{margin:0}@media(max-width:760px){.workspace{grid-template-columns:1fr}.workspace nav{grid-template-columns:repeat(2,minmax(0,1fr))}.two{grid-template-columns:1fr}.panel{padding:1rem}}
.section-group{display:grid;gap:.35rem}.section-group h3{font-size:.78rem;text-transform:uppercase;letter-spacing:.1em;color:#52636b;margin:.55rem .25rem .15rem}.roadmap{display:grid;grid-template-columns:minmax(240px,.8fr) minmax(0,1.3fr);gap:1rem}.roadmap-stages{max-height:70vh;overflow:auto}.flowchart{display:flex;flex-direction:column;align-items:stretch;gap:0}.roadmap-stage-row{display:flex;align-items:center;gap:.25rem;margin:.1rem 0;padding:.3rem;border:1px solid #b8cbd0;border-radius:9px;background:#f8fbfb}.roadmap-stage-row[draggable="true"]{cursor:grab}.roadmap-stage-row:active{cursor:grabbing}.roadmap-stage-row>button:first-child{flex:1;display:grid;gap:.2rem;text-align:left;min-width:0}.flowchart>.roadmap-stage-row>button:first-child{border:0;background:transparent}.connector{height:1.5rem;display:grid;justify-items:center;align-content:center;color:#3b7582}.connector span{width:2px;height:.6rem;background:#7da9b2}.connector b{line-height:.8rem}.stage-actions{display:flex;gap:.2rem;flex:none}.stage-actions button{padding:.35rem .5rem}.roadmap-editor{max-height:78vh;overflow:auto}.roadmap-editor h4{margin-bottom:0}.question-edit,.source-note,.coverage-stage{border:1px solid #d5e0e3;border-radius:6px;padding:.65rem;margin:.5rem 0;background:#fff}.question-edit label{display:grid;gap:.3rem;margin:.5rem 0}.source-note p{overflow-wrap:anywhere}.workflow-tabs{justify-content:flex-start}@media(max-width:760px){.roadmap{grid-template-columns:1fr}}
</style>
