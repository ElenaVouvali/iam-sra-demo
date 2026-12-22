<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { api } from '@/api'
import ChatConversation from '@/components/ChatConversation.vue'

const sections = ['General Interview Guidelines', 'Interview Workflow', 'Knowledge Base', 'Assessment Methodology', 'Chatbot', 'Version Management']
const sectionGroups = [{ name: 'Design', items: sections.slice(0, 4) }, { name: 'Test', items: [sections[4]] }, { name: 'Manage', items: [sections[5]] }]
const profiles = ['citizen', 'organisational', 'technical']
const fieldLabels = { general: 'General conversational principles', citizen: 'Citizen conversational principles', organisational: 'Organisational conversational principles', technical: 'Technical conversational principles', evidence: 'Evidence interpretation', assessment: 'Readiness assessment' }
const blankPassage = () => ({ document: '', source_sha256: '', locator: '', version: '', text: '', city: '', language: 'en', remote_processing_allowed: false })
const section = ref(sections[0])
const selectedRoadmap = ref('citizen'), selectedMethodStage = ref('context'), draggedStage = ref(null)
const roadmap = computed(() => config.value?.roadmaps?.[selectedRoadmap.value])
const methodStages = computed(() => roadmap.value?.stages || [])
const methodStage = computed(() => methodStages.value.find(x => x.id === selectedMethodStage.value) || methodStages.value[0])
const interviewToken = ref(''), studioToken = ref(''), csrf = ref(''), authenticated = ref(false)
const busy = ref(false), error = ref(''), notice = ref(''), state = ref(null), config = ref(null), activeConfig = ref(null), selectedVersion = ref('baseline'), snapshot = ref('')
const chatSessionId = ref('')
const intendedProfile = ref('citizen')
const dirty = computed(() => config.value && JSON.stringify(config.value) !== snapshot.value)
const passing = computed(() => profiles.filter(p => state.value?.previews?.some(x => x.version === selectedVersion.value && x.profile === p && x.release_check_passed && !x.busy)))
const differences = computed(() => config.value && activeConfig.value ? Object.keys(config.value).filter(k => JSON.stringify(config.value[k]) !== JSON.stringify(activeConfig.value[k])) : [])
const canPublish = computed(() => !dirty.value && selectedVersion.value !== state.value?.active && passing.value.length === profiles.length)
const released = computed(() => selectedVersion.value === 'baseline' || state.value?.releases?.some(x => x.version === selectedVersion.value))
const workflowTitle = computed(() => config.value?.retrieval_enabled ? 'Available to eligible hosted interviews when source permissions allow' : 'Off in this saved version')
const roadmapLabels = { citizen: 'Citizen', organisational: 'Organisational', technical: 'Technical' }
const profileLabel = value => ({ citizen: 'Citizen', organisational: 'Organisational', technical: 'Technical' }[value] || 'Not yet established')
const sourceLabel = document => document === 'SRAA Citizen interview example 20min.pdf' ? 'Registered FN citizen example A'
  : document === 'SRAA Citizen interview example 35min.pdf' ? 'Registered FN citizen example B' : document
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
  snapshot.value = JSON.stringify(config.value)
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
    notice.value = 'The source was verified on this device. The file was not uploaded; add the exact reviewed information and its page or section.'
  })
  event.target.value = ''
}
async function startPreview() {
  if (dirty.value) { error.value = 'Save changes before starting an interview.'; return }
  chatSessionId.value = ''; section.value = 'Chatbot'
}
async function openPreview(row) {
  await run(async () => {
    await load(row.version)
    chatSessionId.value = row.session_id; intendedProfile.value = row.profile; section.value = 'Chatbot'
  })
}
async function publish(rollback = false) {
  if (!window.confirm(`${rollback ? 'Restore' : 'Publish'} ${versionName(selectedVersion.value)} for new eligible interviews? Existing interviews will keep their saved version.`)) return
  await run(async () => {
    await call('/v1/studio/releases', 'POST', { version: selectedVersion.value, expected_active: state.value.active, reviewed: true, rollback })
    await refresh(); notice.value = 'Active methodology updated. Existing interviews keep their saved version.'
  })
}
</script>

<template>
  <main class="studio">
    <header class="studio-header"><div><p class="eyebrow">IAM-CC</p><h1>Configurable SRAA</h1><p>Configure, test and review the tool.</p></div></header>
    <section v-if="!authenticated" class="panel gate">
      <h2>Authorised researchers only</h2><p>Private synthetic testing. Use the credentials supplied by your operator, never a provider API key. Real participant data must not be entered here.</p>
      <form @submit.prevent="unlock">
        <label>Interview access code (if not already authenticated)<input v-model="interviewToken" type="password" autocomplete="off" /></label>
        <label>Separate methodology studio code<input v-model="studioToken" type="password" autocomplete="off" required /></label>
        <button class="primary" :disabled="busy || !studioToken">Open Configurable SRAA</button>
      </form>
    </section>
    <template v-else-if="config && state">
      <div class="toolbar"><span>Active: <strong>{{ versionName(state.active) }}</strong></span><span>Selected: <strong>{{ versionName(selectedVersion) }}</strong></span><span class="tag">{{ dirty ? 'Unsaved changes' : 'Saved version' }}</span><div><button type="button" class="primary" :disabled="busy || !dirty" @click="save">Save changes</button></div></div>
      <div class="workspace">
        <nav aria-label="Configurable SRAA sections"><div v-for="group in sectionGroups" :key="group.name" class="section-group"><h3>{{ group.name }}</h3><button v-for="name in group.items" :key="name" type="button" :class="{ selected: section === name }" :aria-current="section === name ? 'page' : undefined" @click="section = name">{{ name }}</button></div></nav>
        <section class="panel content" :aria-label="section">
          <h2>{{ section }}</h2>
          <template v-if="section === sections[0]">
            <p>Define general and profile-specific conversational behaviour.</p>
            <label v-for="key in ['general', ...profiles]" :key="key">{{ fieldLabels[key] }}<textarea v-model="config[key]" rows="6" maxlength="3000" placeholder="Add neutral methodological principles, not participant data." /></label>
          </template>
          <template v-else-if="section === sections[1]">

              <label>Profile-specific roadmap<select v-model="selectedRoadmap" @change="selectedMethodStage = 'context'"><option v-for="(label, key) in roadmapLabels" :key="key" :value="key">{{ label }}</option></select></label>
              <p v-if="selectedRoadmap === 'citizen'">The same adaptive Citizen methodology applies to every interview. The interviewer follows the participant’s knowledge, priorities, experience, evidence and willingness to continue.</p>


              <div class="roadmap"><nav class="roadmap-stages flowchart" aria-label="Methodological roadmap flowchart"><template v-for="(stage, index) in methodStages" :key="stage.id"><div v-if="index" class="connector" aria-hidden="true"><span></span><b>↓</b></div><div class="roadmap-stage-row" draggable="true" @dragstart="draggedStage = index" @dragend="draggedStage = null" @dragover.prevent @drop.prevent="reorderMethodStage(draggedStage, index)"><button type="button" :class="{ selected: stage.id === methodStage?.id }" :aria-pressed="stage.id === methodStage?.id" @click="selectedMethodStage = stage.id"><b>{{ index + 1 }}. {{ stage.name || stage.id }}</b><small>{{ methodStageOrigin(stage) }}</small></button><span class="stage-actions"><button type="button" :disabled="index === 0" :aria-label="`Move ${stage.name} earlier`" @click="moveMethodStage(index, -1)">↑</button><button type="button" :disabled="index === methodStages.length - 1" :aria-label="`Move ${stage.name} later`" @click="moveMethodStage(index, 1)">↓</button><button type="button" :disabled="index === 0" :aria-label="`Remove ${stage.name} from draft`" @click="removeMethodStage(index)">×</button></span></div></template><button type="button" @click="addMethodStage">Add stage</button></nav>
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
            <p>Add information from a source you have reviewed. The original file stays on this device.</p>
            <article v-for="(row, index) in config.passages" :key="index" class="excerpt"><div class="row"><h3>Knowledge entry {{ index + 1 }}</h3><button type="button" @click="config.passages.splice(index, 1)">Remove</button></div>
              <label>Source document (local verification)<input type="file" @change="hashSource($event, row)" /></label>
              <label>Document name<input v-model="row.document" maxlength="180" /></label>
              <label>Page or section<input v-model="row.locator" maxlength="120" /></label><details><summary>Additional source details</summary><div class="two"><label>Version or date<input v-model="row.version" maxlength="80" /></label><label>Geographical applicability<input v-model="row.city" maxlength="80" /></label><label>Language<input v-model="row.language" maxlength="12" /></label></div></details>
              <label>Relevant information<textarea v-model="row.text" rows="5" maxlength="1500" /></label>
              <details><summary>Hosted-use approval</summary><label class="check"><input v-model="row.remote_processing_allowed" type="checkbox" /> I confirm this excerpt has source-specific approval for hosted use.</label><small>New entries stay withheld until this is selected. Verify the source and applicable institutional permission first; approval does not change provider data-sharing settings.</small></details>
            </article>
            <button type="button" :disabled="config.passages.length >= 10" @click="config.passages.push(blankPassage())">Add knowledge</button>
          </template>
          <template v-else-if="section === sections[3]">
            <p>Set guidance for evidence interpretation and readiness assessment separately.</p>
            <p><strong>Citizen scale provenance:</strong> The two registered FN citizen examples use different wording for several CRL levels. Every new Studio citizen interview uses the unchanged nine-level wording from registered source B as its common provisional scoring basis, pending FN methodological review. The scale texts are not merged or rewritten.</p>
            <label v-for="key in ['evidence','assessment']" :key="key">{{ fieldLabels[key] }}<textarea v-model="config[key]" rows="8" maxlength="3000" /></label>
          </template>
          <template v-else-if="section === sections[4]">
            <p>Use fictional scenarios only. Real participant information must not be entered.</p>
            <div class="row"><label>Participant<select v-model="intendedProfile"><option value="citizen">Citizen</option><option value="organisational">Organisational</option><option value="technical">Technical</option></select></label><label>Saved methodology<select :value="selectedVersion" @change="selectVersion($event.target.value)"><option value="baseline">Registered baseline</option><option v-for="v in state.versions" :key="v.id" :value="v.id" :disabled="!v.compatible">{{ versionName(v.id) }}</option></select></label><button class="primary" type="button" :disabled="busy || dirty" @click="startPreview">Start interview</button></div>
            <small v-if="dirty">Save changes before starting the interview.</small>
            <div v-if="chatSessionId" class="row"><label>Saved interviews<select :value="chatSessionId" @change="openPreview(state.previews.find(row => row.session_id === $event.target.value))"><option v-for="row in state.previews" :key="row.session_id" :value="row.session_id">{{ versionName(row.version) }} · {{ profileLabel(row.profile) }} · {{ row.created || row.stage }}</option></select></label><button type="button" @click="chatSessionId=''; startPreview()">New interview</button></div>
            <ChatConversation v-if="!dirty" :key="`${selectedVersion}:${intendedProfile}:${chatSessionId || 'new'}`" :studio-version="selectedVersion" :studio-profile="intendedProfile" :studio-token="studioToken" :studio-session-id="chatSessionId || undefined" @session-change="chatSessionId=$event.id" />
            <details><summary>Saved interview review</summary><p v-if="!state.previews.length">No saved interviews for this researcher.</p><article v-for="row in state.previews" :key="row.session_id" class="result"><div class="row"><strong>{{ versionName(row.version) }} · {{ profileLabel(row.profile) }}</strong><button type="button" :disabled="busy" @click="openPreview(row)">Open interview</button></div><p>{{ row.stage }} · {{ row.scoring_outcome }} · Level {{ row.level ?? '—' }}</p><details v-if="row.methodological_coverage"><summary>Methodological coverage</summary><p>{{ row.methodological_coverage.basis }} Unexamined aspects do not imply low readiness.</p><div v-for="stage in row.methodological_coverage.stages" :key="stage.id" class="coverage-stage"><strong>{{ stage.name }}</strong> · {{ stage.status }}<p v-if="stage.explored_capabilities.length">Explored: {{ stage.explored_capabilities.join(', ') }}</p><p v-if="stage.grounded_evidence_ids.length">Supporting answer references: {{ stage.grounded_evidence_ids.join(', ') }}</p><p v-if="stage.unexamined_aspects.length">Not mapped or not explored: {{ stage.unexamined_aspects.join(', ') }}</p></div><p>Unresolved readiness boundaries: {{ row.methodological_coverage.unresolved_readiness_boundaries.join('; ') || 'None recorded' }}</p></details></article></details>
          </template>
          <template v-else-if="section === sections[5]">
            <p>Drafts are immutable. Publish only after reviewing a completed interview of this exact version for each profile. Publication applies to new eligible interviews; existing sessions remain pinned to their original versions.</p>
            <label>Load version<select :value="selectedVersion" @change="selectVersion($event.target.value)"><option value="baseline">Registered baseline</option><option v-for="v in state.versions" :key="v.id" :value="v.id" :disabled="!v.compatible">{{ versionName(v.id) }}{{ v.compatible ? '' : ' · needs review' }}</option></select></label>
            <p>{{ differences.length ? `${differences.length} configuration areas differ from the active version.` : 'Matches the active version.' }}</p>
            <div class="result"><strong>Completed interview checks</strong><p v-for="p in profiles" :key="p">{{ passing.includes(p) ? '✓' : '—' }} {{ profileLabel(p) }}</p><button class="primary" type="button" :disabled="busy || !canPublish" @click="publish(false)">Publish version</button> <button type="button" :disabled="busy || dirty || !released || selectedVersion === state.active" @click="publish(true)">Restore selected version</button></div>
            <h3>Release history</h3><p v-if="!state.releases.length">No releases yet.</p><div v-for="(r, i) in state.releases" :key="i" class="history">{{ r.kind }} · {{ versionName(r.previous) }} → {{ versionName(r.version) }}<small>{{ r.created }}</small></div>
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
