/** Vue interaction checks using an in-memory renderer; no browser, sockets or GPU. */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
globalThis.Document = class Document {}
globalThis.ShadowRoot = class ShadowRoot {}
globalThis.document = Object.assign(new Document(), { activeElement: null })
const { descriptor } = parse(readFileSync(new URL('../src/components/ChatConversation.vue', import.meta.url), 'utf8'))
const compiled = compileScript(descriptor, { id: 'chat-ui-test', inlineTemplate: true,
 templateOptions: { compilerOptions: { hoistStatic: false } } }).content
const intro = 'Thank you for taking part.\n\nYour experiences matter. You can skip, stop or withdraw.\n\nMessages are screened; progress is temporary.'
const roles = ['Citizen', 'Organisation or institution', 'Technology expert or researcher'].map((label, i) => ({ value: 'ABC'[i], label }))
function snapshot(options = roles, resumed = false) {
 return { id: 'synthetic-session', preview: null, chat: { stage: 'conversation', response_options: options,
  messages: [{ id: 'm1', role: 'assistant', act: 'introduction', text: intro },
   ...(resumed ? [{ id: 'm2', role: 'respondent', text: 'An earlier answer.' }] : []),
   { id: 'm3', role: 'assistant', act: 'question', text: 'Which point of view would you like to use?' }], summary: [], completion: {} } }
}
function node(type, text = '') {
 return { type, text, children: [], props: {}, listeners: {}, parent: null, value: '', tagName: type.toUpperCase(),
  getRootNode() { return globalThis.document }, style: {}, focus() { this.focused = true }, addEventListener(name, fn) { this.listeners[name] = fn }, removeEventListener(name) { delete this.listeners[name] },
  showModal() { this.open = true }, close() { this.open = false } }
}
async function mount(initial = snapshot(), env = {}) {
 const calls = [], session = Vue.shallowRef(initial)
 const flow = { session, boot: { state: Vue.ref('ready'), error: Vue.ref(null) }, operation: { error: Vue.ref(null) }, expired: Vue.ref(false),
  working: Vue.ref(false), ended: Vue.ref(false), inferenceStatus: Vue.ref(null), initialize: async () => {},
  reset: async () => { calls.push({ action: 'reset' }); session.value = snapshot(); return true },
  act: async (action, data) => {
   calls.push({ action, data })
   if (action === 'chat_message') session.value = { ...session.value, chat: { ...session.value.chat, response_options: [],
    messages: [...session.value.chat.messages, { id: 'm4', role: 'respondent', text: data.text },
     { id: 'm5', role: 'assistant', act: 'question', text: 'Which EU city or urban area?' }] } }
   return true
  } }
 const context = vm.createContext({ location: { search: '' }, URLSearchParams, setTimeout, clearTimeout })
 const component = new vm.SourceTextModule(compiled, { context, initializeImportMeta(meta) { meta.env = env } })
 const vueModule = new vm.SyntheticModule(Object.keys(Vue), function () {
  for (const [key, value] of Object.entries(Vue)) this.setExport(key, value)
 }, { context })
 const assessment = new vm.SyntheticModule(['useAssessment'], function () { this.setExport('useAssessment', () => flow) }, { context })
 const access = new vm.SyntheticModule(['default'],function(){this.setExport('default',{render:()=>null})},{context})
 await component.link((name) => name === 'vue' ? vueModule : name.includes('AccessGate') ? access : assessment); await component.evaluate()
 const renderer = Vue.createRenderer({
  createElement: (tag) => node(tag), createText: (text) => node('#text', text), createComment: (text) => node('#comment', text),
  setText: (n, text) => { n.text = text }, setElementText: (n, text) => { n.text = text; n.children = [] },
  parentNode: (n) => n.parent, nextSibling: (n) => n.parent?.children[n.parent.children.indexOf(n) + 1] || null,
  patchProp: (n, key, before, value) => { n.props[key] = value; if (key === 'value') n.value = value },
  insert: (n, parent, anchor = null) => {
   if (n.parent) n.parent.children.splice(n.parent.children.indexOf(n), 1)
   n.parent = parent; const index = anchor ? parent.children.indexOf(anchor) : -1
   if (index < 0) parent.children.push(n); else parent.children.splice(index, 0, n)
  }, remove: (n) => { if (n.parent) n.parent.children.splice(n.parent.children.indexOf(n), 1); n.parent = null },
 })
 const root = node('root'), app = renderer.createApp(component.namespace.default)
 app.component('RouterLink', { props: ['to'], setup: (props, { slots }) => () => Vue.h('a', { href: props.to }, slots.default?.()) })
 app.mount(root); await Vue.nextTick()
 const all = () => { const out = []; const visit = (n) => { out.push(n); n.children.forEach(visit) }; visit(root); return out }
 const text = (n = root) => n.text + n.children.map((child) => text(child)).join(' ')
 const button = (label) => all().find((n) => n.type === 'button' && text(n).includes(label))
 const byId = (id) => all().find((n) => n.props.id === id)
 const click = async (n) => { assert.ok(n); await n.props.onClick(); await Vue.nextTick() }
 return { flow, calls, all, text, button, byId, click, unmount: () => app.unmount() }
}

test('participant information precedes free-text conversation without a model request', async () => {
 const ui = await mount()
 try {
  assert.ok(ui.text().includes(intro)); assert.ok(!ui.byId('chat-message'))
  await ui.click(ui.button('Continue to the conversation'))
  assert.ok(ui.byId('chat-message')); assert.equal(ui.calls.length, 0)
  assert.equal(ui.all().filter(n => n.props.type === 'radio').length, 0)
  assert.ok(!ui.text().includes('Show optional question-review tools'))
 } finally { ui.unmount() }
})
test('partner-review build exposes optional question feedback tools', async () => {
 const ui = await mount(snapshot(), { VITE_PARTNER_REVIEW: '1' })
 try {
  await ui.click(ui.button('Continue to the conversation'))
  assert.ok(ui.text().includes('Show optional question-review tools'))
 }
 finally { ui.unmount() }
})
test('Save exports one JSONL copy without submitting an answer', async () => {
 const ui = await mount(snapshot([], true))
 try {
  await ui.click(ui.button('Save'))
  assert.equal(ui.calls.length, 1); assert.equal(ui.calls[0].action, 'export')
  assert.equal(ui.calls[0].data.format, 'jsonl'); assert.ok(ui.byId('chat-message'))
 } finally { ui.unmount() }
})
test('End distinguishes non-destructive conclusion from withdrawal', async () => {
 const ui = await mount(snapshot([], true))
 try {
  await ui.click(ui.button('Conclude interview'))
  assert.equal(ui.calls[0].action, 'chat_message'); assert.equal(ui.calls[0].data.text, 'stop')
  await ui.click(ui.button('Withdraw and delete'))
  assert.equal(ui.calls[1].action, 'end')
 } finally { ui.unmount() }
})
test('Restart resets the real state and restores participant information', async () => {
 const ui = await mount(snapshot([], true))
 try {
  await ui.click(ui.button('Restart'))
  const buttons = ui.all().filter(n => n.type === 'button' && n.props.onClick)
  const restart = buttons.filter(n => (n.text + n.children.map(c=>c.text).join('')).trim() === 'Restart').at(-1)
  await ui.click(restart)
  assert.equal(ui.calls[0].action, 'reset'); assert.ok(ui.text().includes(intro))
 } finally { ui.unmount() }
})
test('original alternatives remain visible as text', async () => {
 const initial = snapshot(roles, true)
 const question = 'Choose a perspective: A. Citizen, B. Organisation, or C. Researcher.'
 initial.chat.messages.at(-1).text = question
 const ui = await mount(initial)
 try { assert.ok(ui.text().includes(question)); assert.ok(ui.byId('chat-message')) }
 finally { ui.unmount() }
})

test('an open question retains the free-text composer', async () => {
 const ui = await mount(snapshot(roles, true))
 try {
  ui.flow.session.value = snapshot([], true); await Vue.nextTick()
  const composer = ui.byId('chat-message')
  assert.ok(composer)
  assert.notEqual(composer.props.disabled, true)
  assert.ok(ui.button('Send'))
  assert.ok(ui.text().includes('Write in your own words or ask a question.'))
 } finally { ui.unmount() }
})

test('a fallback estimate is visibly separate from a validated readiness result', async () => {
 const initial = snapshot([], true)
 Object.assign(initial.chat, { stage: 'review', profile: 'citizen', suggestion: {
  status: 'unavailable', level: null, explanation: 'The adjacent-level comparison did not pass validation.',
  model_estimate: { status: 'unvalidated_model_suggestion', profile_code: 'CRL', level: 5,
   anchor_label: 'Co-design', citations: [{ evidence_id: 'm8', quote: 'I would require quiet hours.' }] },
 } })
 initial.chat.messages.push({ id: 'm9', role: 'assistant', act: 'assessment_gap', text: 'Unvalidated model estimate: CRL 5 — Co-design. Do you agree or disagree with this estimate? After you choose, you can explain why.' })
 const ui = await mount(initial)
 try {
  assert.ok(ui.text().includes('Unvalidated model estimate: CRL 5 · Co-design'))
  assert.ok(ui.text().includes('Do you agree or disagree with this estimate?'))
  assert.ok(ui.text().includes('Unvalidated model estimate'))
  assert.ok(ui.text().includes('not a validated readiness result'))
  assert.ok(!ui.text().includes('I would require quiet hours.'))
  assert.ok(!ui.text().includes('Supporting words and uncertainty'))
 } finally { ui.unmount() }
})

test('validated result passages stay collapsed and resolve from original messages', async () => {
 const initial=snapshot([],true)
 Object.assign(initial.chat,{stage:'review',profile:'citizen',suggestion:{status:'suggested',level:6,
  anchor:{label:'Informed evaluation'},explanation:'A concise supported result.',
  boundary:'The adjacent level requires evidence of actual influence.',gaps:['No previous opportunity was reported.'],
  citations:[{evidence_id:'m8',quote:'This model-generated quotation must not be used.'}]}})
 initial.chat.messages.push({id:'m7',role:'assistant',act:'question',text:'What evidence would help you compare the options?'},
  {id:'m8',role:'respondent',act:'answer',active:true,in_reply_to:'m7',text:'I would compare delivery time, safety, noise and the road alternative.'},
  {id:'m9',role:'assistant',act:'result_review',text:'Do you agree or disagree with this result?'})
 const ui=await mount(initial)
 try{
  assert.ok(ui.text().includes('Provisional CRL 6 · Informed evaluation'))
  assert.ok(ui.text().includes('No previous opportunity was reported.'))
  assert.ok(ui.text().includes('Why this result?'))
  assert.ok(ui.text().includes('What evidence would help you compare the options?'))
  assert.ok(ui.text().includes('I would compare delivery time, safety, noise and the road alternative.'))
  assert.ok(!ui.text().includes('This model-generated quotation must not be used.'))
  assert.ok(!ui.text().includes('Your responses so far'))
  const disclosure=ui.all().find(n=>n.type==='details' && ui.text(n).includes('Why this result?'))
  assert.ok(disclosure); assert.equal(disclosure.props.open,undefined)
 }finally{ui.unmount()}
})
test('scientific abstention is distinct from assessment processing failure', async () => {
 for (const [status, expected] of [
  ['abstained', 'not establish enough reliable, relevant evidence'],
  ['unavailable', 'This is not a finding about readiness'],
 ]) {
  const initial = snapshot([], true)
  Object.assign(initial.chat, { stage: 'review', profile: 'organisational', suggestion: {
   status, level: null, explanation: 'A synthetic assessment outcome.', model_estimate: null,
  } })
  initial.chat.messages.push({ id: 'm9', role: 'assistant', act: 'assessment_gap', text: 'Assessment review.' })
  const ui = await mount(initial)
  try { assert.ok(ui.text().includes(expected), `${status} explanation was not shown`) }
  finally { ui.unmount() }
 }
})
test('welcome-screen session-clear errors remain visible', async () => {
 const ui = await mount()
 try {
  ui.flow.operation.error.value = { userMessage: 'Synthetic session-clear error' }; await Vue.nextTick()
  assert.ok(ui.text().includes('Synthetic session-clear error'))
 } finally { ui.unmount() }
})

test('an expired session offers a new temporary interview without implying recovery', async () => {
 const ui = await mount(snapshot([], true))
 try {
  ui.flow.session.value = null; ui.flow.expired.value = true; await Vue.nextTick()
  assert.ok(ui.text().includes('temporary interview session has expired'))
  await ui.click(ui.button('Start a new interview'))
  assert.equal(ui.calls[0].action, 'new')
 } finally { ui.unmount() }
})

test('post-review UX feedback is optional and sent through the separate feedback action', async () => {
 const initial = snapshot([], true)
 Object.assign(initial.chat, { stage: 'ended', profile: 'citizen', participant_review: { status: 'agreed' }, reviewer_feedback: null })
 const ui = await mount(initial)
 try {
  assert.ok(ui.text().includes('does not change your interview answers or result'))
  const field = ui.all().find((n) => n.type === 'textarea' && n.props.id === 'reviewer-feedback')
  field.value = 'The questions were clear.'; field.listeners.input({ target: field }); await Vue.nextTick()
  await ui.click(ui.button('Send feedback'))
  assert.equal(ui.calls.at(-1).action, 'chat_feedback')
  assert.equal(ui.calls.at(-1).data.text, 'The questions were clear.')
 } finally { ui.unmount() }
})
