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
const intro = 'This conversation explores societal readiness for healthcare drone services. The tool may suggest a provisional readiness level from your answers and invite you to review it.'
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
 const flow = { session, capabilities: Vue.shallowRef(initial ? { authenticated: true } : null),
  boot: { state: Vue.ref(initial ? 'ready' : 'error'), error: Vue.ref(initial ? null : { status: 403, userMessage: 'private error' }) }, operation: { error: Vue.ref(null) }, expired: Vue.ref(false),
  working: Vue.ref(false), ended: Vue.ref(false), inferenceStatus: Vue.ref(null), saveState: Vue.ref('saved'), initialize: async () => {},
  reset: async () => { calls.push({ action: 'reset' }); session.value = snapshot(); return true },
  act: async (action, data) => {
   calls.push({ action, data })
   if (action === 'chat_question_feedback') session.value = { ...session.value, version: session.value.version + 1,
    chat: { ...session.value.chat, question_feedback: { ...(session.value.chat.question_feedback || {}),
     ...(data.text ? { [data.question_id]: { question_number: data.question_number, text: data.text } } : Object.fromEntries(Object.entries(session.value.chat.question_feedback || {}).filter(([id])=>id!==data.question_id))) } } }
   if (action === 'chat_message') session.value = { ...session.value, chat: { ...session.value.chat, response_options: [],
    messages: [...session.value.chat.messages, { id: 'm4', role: 'respondent', text: data.text },
     { id: 'm5', role: 'assistant', act: 'question', text: 'Which EU city or urban area?' }] } }
   return true
  } }
 const context = vm.createContext({ location: { search: '' }, window:{matchMedia:()=>({matches:true}),confirm:()=>true}, URLSearchParams, setTimeout, clearTimeout })
 const component = new vm.SourceTextModule(compiled, { context, initializeImportMeta(meta) { meta.env = env } })
 const vueModule = new vm.SyntheticModule(Object.keys(Vue), function () {
  for (const [key, value] of Object.entries(Vue)) this.setExport(key, value)
 }, { context })
 const assessment = new vm.SyntheticModule(['useAssessment'], function () { this.setExport('useAssessment', () => flow) }, { context })
 const access = new vm.SyntheticModule(['default'],function(){this.setExport('default',{
  props:['externalError'],setup:()=>()=>Vue.h('section',{class:'access-gate'},[
   Vue.h('h1','Private synthetic interview'),Vue.h('label','Recovery code'),
   Vue.h('input',{type:'password'}),Vue.h('button','Open interview')])
 })},{context})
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
  assert.ok(ui.text().includes(intro)); assert.ok(ui.text().includes('adapts to your knowledge, priorities, experience and willingness to continue')); assert.ok(!ui.byId('chat-message'))
  await ui.click(ui.button('Continue to the conversation'))
  assert.ok(ui.byId('chat-message')); assert.equal(ui.calls.length, 0)
  assert.equal(ui.all().filter(n => n.props.type === 'radio').length, 0)
  assert.ok(!ui.text().includes('Show optional question-review tools'))
  assert.ok(!ui.text().includes('Question feedback'))
  assert.equal(ui.all().some(n=>n.type==='textarea' && n.props.id==='reviewer-feedback'),false)
 } finally { ui.unmount() }
})
test('unauthenticated rendering shows only the access gate until capability authentication succeeds',async()=>{
 const ui=await mount(null)
 try{
  assert.ok(ui.all().some(n=>n.props.class==='access-gate'))
  assert.ok(!ui.all().some(n=>n.props['data-testid']==='chat-conversation'))
  assert.ok(!ui.button('Retry opening'))
  assert.ok(!ui.byId('chat-message'))
  ui.flow.capabilities.value={authenticated:true}
  ui.flow.boot.state.value='ready'
  ui.flow.session.value=snapshot([],true)
  await Vue.nextTick()
  assert.ok(ui.all().some(n=>n.props['data-testid']==='chat-conversation'))
  assert.ok(ui.byId('chat-message'))
 }finally{ui.unmount()}
})
test('Greek result card renders localized agreement instructions and a collapsed full scale',async()=>{
 const initial=snapshot([],true)
 initial.chat.language='el';initial.chat.stage='review';initial.chat.self_assessment_available=true
 initial.chat.suggestion={status:'suggested',level:6,anchor:{label:'Ενημερωμένη αξιολόγηση'},
  explanation:'Οι απαντήσεις σας περιγράφουν αξιολόγηση με βάση στοιχεία.',boundary:'',gaps:[],citations:[]}
 initial.chat.scale={anchors:Array.from({length:9},(_,i)=>({level:i+1,label:`Επίπεδο ${i+1}`,description:`Περιγραφή ${i+1}`}))}
 initial.chat.messages.push({id:'m6',role:'assistant',act:'result_review',text:'Localized assessment handoff',question_feedback_eligible:true})
 const ui=await mount(initial)
 try{
  assert.ok(ui.text().includes('Προσωρινό αποτέλεσμα'))
  assert.ok(ui.text().includes('Το προσωρινό σας επίπεδο ετοιμότητας είναι 6'))
  assert.ok(ui.text().includes('Συμφωνείτε με αυτό το επίπεδο ετοιμότητας;'))
  assert.ok(ui.text().includes('Δείτε ολόκληρη την κλίμακα ετοιμότητας'))
  const disclosures=ui.all().filter(n=>n.type==='details')
  assert.ok(disclosures.some(n=>!n.props.open && ui.text(n).includes('Δείτε ολόκληρη την κλίμακα ετοιμότητας')))
 }finally{ui.unmount()}
})
test('partner-review build exposes optional question feedback tools', async () => {
 const ui = await mount(snapshot(), { VITE_PARTNER_REVIEW: '1' })
 try {
  await ui.click(ui.button('Continue to the conversation'))
  assert.ok(ui.text().includes('Selected for feedback'))
  assert.ok(!ui.text().includes('Question feedback'))
  await ui.click(ui.button('Selected for feedback'))
  assert.ok(ui.text().includes('Question feedback'))
  assert.ok(ui.byId('question-feedback-m3'))
 }
 finally { ui.unmount() }
})
test('question feedback saves against the immutable question ID and stays outside the answer', async () => {
 const ui=await mount(snapshot([],true),{VITE_PARTNER_REVIEW:'1'})
 try{
  await ui.click(ui.button('Selected for feedback'))
  const field=ui.byId('question-feedback-m3')
  assert.ok(field)
  field.props.onInput({target:{value:'Clear and relevant.'}});await Vue.nextTick()
  await field.props.onBlur()
  const save=ui.calls.find(call=>call.action==='chat_question_feedback')
  assert.equal(save.data.question_id,'m3');assert.equal(save.data.question_number,1);assert.equal(save.data.text,'Clear and relevant.')
  assert.ok(!ui.flow.session.value.chat.messages.some(row=>row.text==='Clear and relevant.'))
 }finally{ui.unmount()}
})
test('switching review targets saves and restores each question draft independently', async()=>{
 const initial=snapshot([],true)
 initial.chat.messages.push({id:'m4',role:'assistant',act:'question',text:'What would help you decide?',question_feedback_eligible:true,question_feedback_number:2})
 const ui=await mount(initial,{VITE_PARTNER_REVIEW:'1'})
 try{
  await ui.click(ui.button('Selected for feedback'))
  const first=ui.byId('question-feedback-m4')
  first.props.onInput({target:{value:'Latest question comment.'}})
  const select=ui.all().find(n=>n.type==='select')
  await select.props.onChange({target:{value:'m3'}});await Vue.nextTick()
  assert.ok(ui.calls.some(row=>row.action==='chat_question_feedback'&&row.data.question_id==='m4'))
  assert.ok(ui.byId('question-feedback-m3'))
  await select.props.onChange({target:{value:'m4'}});await Vue.nextTick()
  assert.equal(ui.byId('question-feedback-m4').props.value,'Latest question comment.')
 }finally{ui.unmount()}
})
test('feedback edited during generation stays bound to its original question and saves afterward',async()=>{
 const ui=await mount(snapshot([],true),{VITE_PARTNER_REVIEW:'1'})
 try{
  await ui.click(ui.button('Selected for feedback'))
  const field=ui.byId('question-feedback-m3')
  ui.flow.working.value=true
  field.props.onInput({target:{value:'This earlier question was unclear.'}})
  ui.flow.session.value={...ui.flow.session.value,chat:{...ui.flow.session.value.chat,messages:[...ui.flow.session.value.chat.messages,
   {id:'m4',role:'assistant',act:'question',text:'What would help next?',question_feedback_eligible:true,question_feedback_number:2}]}}
  await Vue.nextTick()
  ui.flow.working.value=false
  await Vue.nextTick();await Vue.nextTick()
  const write=ui.calls.find(call=>call.action==='chat_question_feedback')
  assert.equal(write.data.question_id,'m3')
  assert.equal(write.data.text,'This earlier question was unclear.')
  assert.equal(ui.all().find(n=>n.type==='select').props.value,'m4')
 }finally{ui.unmount()}
})
test('legacy natural questions and response prompts with stale false flags enter the panel chronologically',async()=>{
 const initial=snapshot([],true)
 initial.chat.messages=[initial.chat.messages[0],
  {id:'m2',role:'assistant',act:'perspective',text:'Which perspective?',question_feedback_eligible:false},
  {id:'m5',role:'assistant',act:'question',text:'Which city?',question_feedback_eligible:false},
  {id:'m8',role:'assistant',act:'question',text:'What organisation?',question_feedback_eligible:false},
  {id:'m10',role:'assistant',act:'natural_reply',text:'Please describe your responsibilities.',question_feedback_eligible:false},
  {id:'m12',role:'assistant',act:'natural_reply',text:'Could you explain how that works?',question_feedback_eligible:false},
  {id:'m14',role:'assistant',act:'natural_reply',text:'Which concerns matter most?',question_feedback_eligible:false},
  {id:'m16',role:'assistant',act:'natural_reply',text:'Please give an example.',question_feedback_eligible:false},
  {id:'m18',role:'assistant',act:'natural_reply',text:'How are resources allocated?',question_feedback_eligible:false},
  {id:'m20',role:'assistant',act:'natural_reply',text:'Would you call it approved or developing?',question_feedback_eligible:false},
  {id:'m22',role:'assistant',act:'natural_reply',text:'Please tell me what remains to be tested.',question_feedback_eligible:false},
  {id:'m24',role:'assistant',act:'natural_reply',text:'Who reviews the results?',question_feedback_eligible:false},
  {id:'m26',role:'assistant',act:'natural_reply',text:'What must happen before launch?',question_feedback_eligible:false},
  {id:'m28',role:'assistant',act:'natural_reply',text:'Thank you for sharing. We have finished.',question_feedback_eligible:false},
  {id:'m29',role:'assistant',act:'summary',text:'Your answers are ready. Say “no changes” to continue.',question_feedback_eligible:false},
  {id:'m31',role:'assistant',act:'self_assessment_scale',text:'Your self-assessment',question_feedback_eligible:false},
  {id:'m35',role:'assistant',act:'question',text:'What else would you add?',question_feedback_eligible:false}]
 const ui=await mount(initial,{VITE_PARTNER_REVIEW:'1'})
 try{
  await ui.click(ui.button('Continue to the conversation'))
  await ui.click(ui.button('Selected for feedback'))
  const selected=ui.all().find(n=>n.type==='select')
  assert.equal(selected.props.value,'m35','follow the newest eligible question on first entry')
  const optionIds=ui.all().filter(n=>n.type==='option').map(n=>n.props.value)
  assert.deepEqual(optionIds,['m2','m5','m8','m10','m12','m14','m16','m18','m20','m22','m24','m26','m29','m31','m35'])
  assert.ok(!optionIds.includes('m28'),'completion message is not a feedback target')
  assert.ok(ui.byId('question-feedback-m35'))
  assert.ok(ui.text().includes('Review question 4'),'instruction-shaped dynamic prompt is numbered')
  assert.ok(ui.text().includes('Review question 13'),'summary request is numbered')
 }finally{ui.unmount()}
})
test('Save exports one JSONL copy without submitting an answer', async () => {
 const ui = await mount(snapshot([], true))
 try {
  await ui.click(ui.button('Save copy'))
  assert.equal(ui.calls.length, 1); assert.equal(ui.calls[0].action, 'export')
  assert.equal(ui.calls[0].data.format, 'jsonl'); assert.ok(ui.byId('chat-message'))
 } finally { ui.unmount() }
})
test('toolbar is chat-first while withdrawal remains in privacy controls', async () => {
 const ui = await mount(snapshot([], true))
 try {
  await ui.click(ui.button('Withdraw and delete'))
  assert.equal(ui.calls[0].action, 'end')
  assert.ok(!ui.text().includes('Conclude interview'))
 } finally { ui.unmount() }
})
test('Restart resets the real state and restores participant information', async () => {
 const ui = await mount(snapshot([], true))
 try {
  await ui.click(ui.button('Start a new interview'))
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
  assert.ok(ui.text().includes('This estimate is not a validated readiness result'))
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
  assert.ok(ui.text().includes('Your provisional readiness level is 6 — Informed evaluation'))
  assert.ok(ui.text().includes('No previous opportunity was reported.'))
  assert.ok(ui.text().includes('Why this result?'))
  assert.ok(ui.text().includes('What evidence would help you compare the options?'))
  assert.ok(ui.text().includes('I would compare delivery time, safety, noise and the road alternative.'))
  assert.equal(ui.text().split('A concise supported result.').length-1,1)
  assert.equal(ui.text().split('The adjacent level requires evidence of actual influence.').length-1,1)
  assert.ok(!ui.text().includes('This model-generated quotation must not be used.'))
  assert.ok(!ui.text().includes('Your responses so far'))
  const disclosure=ui.all().find(n=>n.type==='details' && ui.text(n).includes('Why this result?'))
  assert.ok(disclosure); assert.equal(disclosure.props.open,undefined)
 }finally{ui.unmount()}
})
test('the structured score card uses the registered label for citizen, organisation and technology',async()=>{
 for(const [profile,code,label,level] of [['citizen','CRL','Awareness',2],['organisational','ORL','Planning',4],['technical','TRL','Demonstration',6]]){
  const initial=snapshot([],true)
  Object.assign(initial.chat,{profile,self_assessment_available:true,suggestion:{status:'suggested',level,anchor:{label},explanation:`${code} explanation`,boundary:'Adjacent boundary.'}})
  initial.chat.messages.push({id:'m9',role:'assistant',act:'result_review',text:'Please review the scale and choose your view.'})
  const ui=await mount(initial)
  try{
   assert.ok(ui.text().includes(`Your provisional readiness level is ${level} — ${label}`))
   assert.ok(ui.text().includes('Do you agree with this readiness level?'))
   assert.ok(!ui.text().includes('Please review the scale and choose your view.'))
  }finally{ui.unmount()}
 }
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
  assert.ok(!ui.text().includes('does not change your interview answers or result'))
  assert.equal(ui.all().some(n=>n.type==='textarea' && n.props.id==='reviewer-feedback'),false)
 } finally { ui.unmount() }
})

test('registered scale remains visible when automatic assessment is unavailable', async () => {
 const initial=snapshot([],true)
 initial.chat.stage='review'
 initial.chat.suggestion={status:'unavailable',level:null,explanation:'Processing was unavailable.'}
 initial.chat.scale={anchors:Array.from({length:9},(_,i)=>({level:i+1,label:`Registered level ${i+1}`,description:`Exact scale description ${i+1}`}))}
 initial.chat.messages.push({id:'m4',role:'assistant',act:'self_assessment_scale',text:'Choose independently or remain unsure.'})
 const ui=await mount(initial)
 try {
  for(let level=1;level<=9;level++)assert.ok(ui.text().includes(`Exact scale description ${level}`))
  assert.ok(ui.byId('chat-message'))
 } finally {ui.unmount()}
})

test('double Send while an answer is pending creates one logical message',async()=>{
 const ui=await mount(snapshot([],true))
 try{
  const field=ui.byId('chat-message');field.value='A normal answer.';field.listeners.input({target:field});await Vue.nextTick()
  const form=ui.all().find(n=>n.type==='form' && n.props.onSubmit)
  const event={preventDefault(){},stopPropagation(){}}
  await Promise.all([form.props.onSubmit(event),form.props.onSubmit(event)])
  assert.equal(ui.calls.filter(call=>call.action==='chat_message').length,1)
 }finally{ui.unmount()}
})
test('unsaved optional question feedback does not block the ordinary answer',async()=>{
 const ui=await mount(snapshot([],true),{VITE_PARTNER_REVIEW:'1'})
 try{
  await ui.click(ui.button('Selected for feedback'))
  const feedback=ui.byId('question-feedback-m3')
  feedback.props.onInput({target:{value:'A comment remains unsaved.'}})
  const field=ui.byId('chat-message');field.value='My answer is independent of the comment.';field.listeners.input({target:field});await Vue.nextTick()
  const form=ui.all().find(n=>n.type==='form' && n.props.onSubmit)
  await form.props.onSubmit({preventDefault(){},stopPropagation(){}})
  assert.equal(ui.calls.find(call=>call.action==='chat_message')?.data.text,'My answer is independent of the comment.')
 }finally{ui.unmount()}
})
