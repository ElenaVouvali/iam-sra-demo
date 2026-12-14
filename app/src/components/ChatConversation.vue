<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AccessGate from '@/components/AccessGate.vue'
import { useAssessment } from '@/composables/useAssessment'
const emit=defineEmits(['session-change'])
const reviewerTools=ref(false), pendingSend=ref(false)
const flow = useAssessment({ mode: 'chat', depth: 'short', assisted: new URLSearchParams(location.search).get('assisted') === '1' })
const { session, boot, operation, working, inferenceStatus, ended: sessionEnded } = flow
defineExpose({refreshSession:()=>flow.act('refresh')})
const chat = computed(() => session.value?.chat)
const draft = ref(''), feedbackDraft = ref(''), questionFeedbackDrafts = ref({}), notice = ref(''), endDialog = ref(null), ending = ref(false)
const ended = computed(() => chat.value?.stage === 'ended')
const introducedSession = ref(null), conversationStart = ref(null)
const introduction = computed(() => chat.value?.messages.find((m) => m.act === 'introduction'))
const showIntroduction = computed(() => introduction.value && !sessionEnded.value
 && introducedSession.value !== session.value?.id && !chat.value.messages.some((m) => m.role === 'respondent'))
const conversationMessages = computed(() => chat.value?.messages.filter((m) => m.act !== 'introduction') || [])
const choiceDisplay = computed(() => {
 const options = chat.value?.conversation_ui === 'free_text' ? [] : chat.value?.response_options || []
 const message = conversationMessages.value.filter((m) => m.role === 'assistant').at(-1)
 if (!options.length || !message) return { options: [], questionId: null, prompt: '' }
 const inlineList = options.map((o, i) => `${i === options.length - 1 ? 'or ' : ''}${o.value}. ${o.label}`).join(', ')
 const lines = message.text.replace(inlineList, '').replace(/:\s*\./g, '.').split('\n'), hidden = new Set()
 const optionLine = (line) => line.match(/^([A-E])(?:\.\s+|\s+—\s+)(.*)$/)
 const cards = options.map((option) => {
  const index = lines.findIndex((line) => {
   const match = optionLine(line)
   return match?.[1] === option.value && match[2].trim() === option.label
  })
  if (index < 0) return option
  hidden.add(index)
  const description = []
  for (let i = index + 1; i < lines.length && lines[i].trim() && !optionLine(lines[i]); i++) {
   description.push(lines[i]); hidden.add(i)
  }
  return { ...option, description: description.join('\n') }
 })
 return { options: cards, questionId: message.id,
  prompt: lines.filter((_, i) => !hidden.has(i)).join('\n').replace(/\n{3,}/g, '\n\n').trim() }
})
watch(() => session.value?.version, () => emit('session-change',{id:session.value?.id,version:session.value?.version,busy:working.value}))
watch(() => chat.value?.messages.at(-1)?.id, async () => {
 const el=conversationStart.value, bottom=!el || el.scrollHeight-el.scrollTop-el.clientHeight<80
 await nextTick(); if(bottom && conversationStart.value) conversationStart.value.scrollTop=conversationStart.value.scrollHeight
})
function composerKey(event) {
 if(event.key==='Enter' && !event.shiftKey && !event.isComposing){event.preventDefault();send()}
}
function grow(event){event.target.style.height='auto';event.target.style.height=Math.min(180,event.target.scrollHeight)+'px'}
const responseOptions = computed(() => choiceDisplay.value.options)
const selectedChoice = ref('')
const longWait = ref(false)
let longWaitTimer = null
watch(working, (busy) => {
 clearTimeout(longWaitTimer); longWait.value = false
 if (busy) longWaitTimer = setTimeout(() => { longWait.value = true }, 30000)
})
onBeforeUnmount(() => clearTimeout(longWaitTimer))
watch(() => `${session.value?.id}:${chat.value?.messages.at(-1)?.id}`, () => {
 selectedChoice.value = ''
})
async function beginConversation() {
 introducedSession.value = session.value.id
 await nextTick()
 conversationStart.value?.focus()
}
async function sendChoice() {
 if (!selectedChoice.value || working.value || !responseOptions.value.some((o) => o.value === selectedChoice.value)) return
 const ok = await flow.act('chat_message', { text: selectedChoice.value })
 notice.value = ok ? 'Response ready below.' : 'Your selection is retained. Please check the error.'
}
async function send() {
 if (!draft.value.trim() || working.value) return
 const submitted = draft.value
 pendingSend.value=true
 const ok = await flow.act('chat_message', { text: submitted })
 pendingSend.value=false
 if (ok && !session.value?.preview && draft.value === submitted) draft.value = ''
 if (!session.value) return
 notice.value = ok ? 'Response ready below.' : 'Your draft is retained. Please check the error.'
}
async function submitFeedback() {
 if (working.value || chat.value?.reviewer_feedback) return
 const ok = await flow.act('chat_feedback', { text: feedbackDraft.value })
 if (ok) notice.value = feedbackDraft.value.trim() ? 'Thank you. Your feedback was recorded separately.' : 'Feedback skipped.'
}
function questionNumber(message) {
 const match = /^m(\d+)$/.exec(message?.id || '')
 return match ? Number(match[1]) : null
}
function canCommentOnQuestion(message) {
 return reviewerTools.value && message?.role === 'assistant' && message.act !== 'introduction' && message.text?.includes('?')
}
async function submitQuestionFeedback(message) {
 const number = questionNumber(message), text = questionFeedbackDrafts.value[message.id]?.trim()
 if (!number || !text || working.value) return
 const ok = await flow.act('chat_question_feedback', { question_number: number, text })
 if (ok) notice.value = 'Question feedback saved separately from your answer and readiness result.'
}
async function sendControl(text) {
 if (!working.value) await flow.act('chat_message', { text })
}
async function confirmCleaned() {
 const ok = await flow.act('confirm_cleaned', { preview_id: session.value.preview.id })
 if (ok && !session.value?.preview) draft.value = ''
}
async function start() {
 await flow.initialize()
 if (boot.state.value === 'ready' && !session.value) await flow.act('new')
}
async function endSession() {
 endDialog.value.close()
 ending.value = true
 const ok = await flow.act('end')
 ending.value = false
 if (ok) {
  draft.value = ''
  notice.value = 'This temporary session has ended. Downloaded copies remain with you.'
 }
}
async function restart() {
 if (working.value) return
 const ok = session.value ? await flow.reset() : await flow.act('new')
 if (ok) { draft.value = ''; introducedSession.value = null }
}
onMounted(start)
</script>

<template>
 <AccessGate v-if="boot.error.value?.status === 403" @ready="start" />
 <article class="chat wrap" data-testid="chat-conversation">
  <header><h1>Let's talk about drones</h1><p>AI-assisted conversation · your experience and what matters to you</p></header>
  <section v-if="showIntroduction" class="introduction" aria-labelledby="chat-welcome-title" data-testid="chat-introduction">
   <h2 id="chat-welcome-title">Before we begin</h2>
   <details><summary>Full introduction and processing notice</summary><p>{{ introduction.text }}</p></details>
   <p>This AI-assisted research conversation explores healthcare drone deliveries and what matters to you. You can ask questions, decline to answer, pause or leave at any time. Please avoid names, private addresses and sensitive details. Interpretations and results are provisional.</p>
   <p v-if="operation.error.value" role="alert">{{ operation.error.value.userMessage }}</p>
   <RouterLink to="/privacy">Full privacy and retention details</RouterLink>
   <div class="row"><button class="btn accent" :disabled="working" @click="beginConversation">Continue to the conversation</button><button class="btn secondary" :disabled="working" @click="endDialog.showModal()">Leave and clear session</button></div>
  </section>
  <template v-else>
  <p v-if="inferenceStatus?.mode === 'on_demand'" role="status">
   <template v-if="inferenceStatus.state === 'loading'">Preparing your response…</template>
   <template v-else-if="inferenceStatus.state === 'unavailable'">I could not prepare a response just now. Your earlier answers are safe; please try again shortly.</template>
   <template v-else></template>
  </p>
  <p v-if="chat?.completion?.partial" role="status">This is a partial interview. Unexplored or uncertain points do not automatically lower readiness.</p>
  <p v-if="chat?.completion?.evidence_sufficiency === 'unassessed'" role="status">This interview ended without a readiness assessment.</p>
  <details class="sra-disclosure"><summary>Privacy, help and conversation options</summary>
   <p>Please avoid names, contact details and sensitive information. This AI-assisted research prototype screens messages before processing. Your words are self-reports; generated interpretations and results are provisional.</p>
   <p v-if="chat?.retention === 'authorised_browser_until_expiry'">This browser can resume the saved interview until it expires. You can delete the conversation or download a copy. Nothing here enables training.</p>
   <p v-else>Progress and wording preferences are held temporarily in memory. Download a copy to keep them. Saving, cross-day resume and contact follow-up are unavailable. Nothing here enables training.</p>
   <p>You can type “I don't know”, “skip this question”, “stop”, “simplify”, “go back”, “keep it short”, “more detail”, or ask to change topic. You do not need to remember commands; ordinary language is welcome. To see two alternative wordings, ask “show two ways of asking that”. English is the tested language.</p>
   <p v-if="chat?.assisted">Facilitator mode: type the respondent's own words. Do not supply answers for them. This assistance is recorded in the report.</p>
   <label><input v-model="reviewerTools" type="checkbox" /> Show optional question-review tools</label>
   <RouterLink to="/privacy">Full privacy and retention details</RouterLink>
   <div class="row"><button v-if="chat && !ended" class="btn secondary sm" :disabled="working" @click="sendControl('pause')">Pause</button><button v-if="chat && !ended && chat.stage==='conversation'" class="btn secondary sm" :disabled="working" @click="sendControl('skip this question')">Skip this question</button><button v-if="chat && !ended" class="btn secondary sm" :disabled="working" @click="sendControl('stop')">Finish with a partial record</button><button class="btn secondary sm" :disabled="working" @click="restart">New conversation</button><button v-if="session" class="btn secondary sm" :disabled="ending || working" @click="endDialog.showModal()">End and clear session</button></div>
  </details>
  <p v-if="sessionEnded" role="status">Your temporary session has ended. Downloaded copies remain with you.</p>
  <p v-if="boot.state.value === 'loading'" role="status">Opening the conversation…</p>
  <div v-if="boot.error.value" role="alert"><p>{{ boot.error.value.userMessage }}</p><button class="btn secondary" @click="start">Retry opening</button></div>
  <div v-if="operation.error.value" role="alert"><p>{{ operation.error.value.userMessage }} Earlier answers are retained.</p><button class="btn secondary" :disabled="working" @click="session?.retry_draft ? flow.retry() : flow.act('refresh')">{{ session?.retry_draft ? 'Retry this response' : 'Refresh conversation' }}</button></div>
  <div v-if="session?.retry_draft && !operation.error.value && !working" role="status">
   <p>The last reply was interrupted. You can retry the saved message or type a new one.</p>
   <button class="btn secondary" @click="flow.retry()">Retry saved message</button>
  </div>
  <ol v-if="chat" ref="conversationStart" tabindex="-1" class="messages" aria-label="Conversation">
   <li v-for="message in conversationMessages" :key="message.id" :class="message.role">
    <span class="sr-only">{{ message.role === 'assistant' ? 'AI assistant' : 'You' }}</span>
  <section v-if="chat?.suggestion && ['result_review', 'assessment_gap'].includes(message.act)" aria-label="Assessment result"><h2>{{ chat.suggestion.level ? 'Provisional result' : 'Assessment result' }}</h2><p v-if="chat.suggestion.level"><b>Provisional {{ {citizen:'CRL',organisational:'ORL',technical:'TRL'}[chat.profile] }} {{ chat.suggestion.level }} · {{ chat.suggestion.anchor?.label }}</b></p><template v-else-if="chat.suggestion.model_estimate"><p><b>Unvalidated model estimate: {{ chat.suggestion.model_estimate.profile_code }} {{ chat.suggestion.model_estimate.level }} · {{ chat.suggestion.model_estimate.anchor_label }}</b></p><p>This is not a validated readiness result. Please use the registered scale and your own review; this estimate is not treated as an accepted assessment.</p></template><p v-else-if="chat.suggestion.status === 'unavailable'">The assessment could not be completed because of a processing or permission problem. This is not a finding about readiness.</p><p v-else>No provisional number is shown because the interview did not establish enough reliable, relevant evidence for a defensible readiness level.</p><template v-if="chat.suggestion.level"><p>{{ chat.suggestion.explanation }}</p><p v-if="chat.suggestion.boundary">{{ chat.suggestion.boundary }}</p></template></section>
    <p>{{ message.id === choiceDisplay.questionId ? choiceDisplay.prompt : message.text }}</p>
    <p v-if="message.resource?.id === 'easa_basics'"><a :href="message.resource.url" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">{{ message.resource.label }}</a></p>
    <details v-if="canCommentOnQuestion(message)" class="question-feedback">
     <summary>{{ chat?.question_feedback?.[message.id] ? 'Question feedback (saved)' : 'Leave feedback on this question' }}</summary>
     <label :for="`question-feedback-${message.id}`">Optional reviewer comment</label>
     <p v-if="chat?.question_feedback?.[message.id]" class="saved-question-feedback">Saved comment: “{{ chat.question_feedback[message.id].text }}”</p>
     <textarea :id="`question-feedback-${message.id}`" v-model="questionFeedbackDrafts[message.id]" class="input" rows="2" maxlength="1200" placeholder="Was this question clear, relevant or repetitive?" />
     <p class="t-small">Saved separately from the respondent's answer and readiness evidence.</p>
     <button class="btn secondary sm" :disabled="working || !questionFeedbackDrafts[message.id]?.trim()" @click="submitQuestionFeedback(message)">{{ chat?.question_feedback?.[message.id] ? 'Update feedback' : 'Save feedback' }}</button>
    </details>
  <section v-if="(message.scale || chat?.scale) && ['scale_disclosure', 'methodology', 'self_assessment_scale'].includes(message.act)" aria-label="Scale disclosure"><h2>Readiness scale</h2><p>This registered scale describes levels of readiness. The tool's suggestion is provisional and based on the interview.</p><ol><li v-for="anchor in (message.scale || chat.scale).anchors" :key="anchor.level"><b>{{ anchor.level }} · {{ anchor.label }}</b><p>{{ anchor.description }}</p></li></ol></section>

   </li>
   <li v-if="pendingSend" class="respondent" role="status">Message sent · preparing a reply…</li>
  </ol>
  <section v-if="chat?.pending_comparison" aria-label="Optional wording preference">
   <p v-for="(variant, index) in chat.pending_comparison.variants" :key="variant.response_id"><b>{{ index + 1 }}.</b> {{ variant.text }}</p>
  </section>
  <section v-if="chat?.summary?.length" aria-label="Your conversation summary"><h2>Your responses so far</h2><p>These are original responses from the conversation, shown for you to review. They are not an assessment. Your full conversation remains above and in the download. Please correct anything missing or misunderstood.</p><article v-for="(item, index) in chat.summary" :key="item.evidence_id || index"><p v-if="item.question" class="muted">{{ item.question }}</p><blockquote>{{ item.quote }}</blockquote></article></section>
  <section v-if="chat?.initial_suggestion" aria-label="Initial provisional result"><h2>Initial result · review pending</h2><p>{{ chat.initial_suggestion.level ? `Initial provisional level ${chat.initial_suggestion.level}` : 'The initial result was an abstention.' }}</p><p>{{ chat.initial_suggestion.explanation }}</p><p>Additional information has been recorded separately. This has not been reassessed.</p></section>
  <section v-if="chat?.participant_review" aria-label="Your review"><h2>Your review</h2><p>{{ chat.participant_review.text }}</p><p>{{ chat.participant_review.status === 'agreed' ? 'You explicitly agreed with the provisional result.' : chat.participant_review.status === 'completed_without_numeric_result' ? 'Completed without a numeric result.' : 'Review pending. Your view and additional evidence are recorded separately; the initial result is unchanged.' }}</p></section>
  <div v-if="session?.preview" class="alert" data-testid="chat-cleaned-preview"><h2>Check the cleaned message</h2><p>Some private details were removed. Use this only if it still says what you meant.</p><p>{{ session.preview.fields.text }}</p><div class="row"><button class="btn secondary" :disabled="working" @click="confirmCleaned">Use cleaned message</button><button class="btn secondary" :disabled="working" @click="flow.act('discard_preview')">Return to editing</button></div></div>
  <fieldset v-if="chat && !ended && !session.preview && responseOptions.length" class="answer-options" :disabled="working" data-testid="chat-answer-options">
    <legend>Choose one answer</legend>
    <label v-for="option in responseOptions" :key="option.value" class="answer-option" :class="{ selected: selectedChoice === option.value }">
     <input type="radio" name="chat-answer" :value="option.value" :checked="selectedChoice === option.value" @change="selectedChoice = option.value" />
     <span><b>{{ option.value }}.</b> {{ option.label }}<small v-if="option.description" class="option-description">{{ option.description }}</small></span>
    </label>
    <div class="row"><button class="btn accent" type="button" :disabled="working || !selectedChoice" @click="sendChoice">Send answer</button></div>
  </fieldset>
  <form v-if="chat && !ended && !session.preview" class="composer" @submit.prevent="send">
   <label for="chat-message">Your message</label><textarea id="chat-message" v-model="draft" @keydown="composerKey" @input="grow" class="input" rows="1" maxlength="1800" aria-describedby="chat-hint" />
   <p id="chat-hint" class="t-small">Write in your own words or ask a question. Enter sends; Shift+Enter adds a new line.</p>
   <button class="btn accent" :disabled="working || !draft.trim()">Send</button>
  </form>
  <details v-if="ended && chat?.participant_review"><summary>Explore your questions further</summary><p>The baseline assessment is complete. Further learning is separate from this result; it does not increase readiness automatically. A new assessment would be needed to evaluate later progress.</p></details>
  <section v-if="ended && chat?.participant_review && !chat?.reviewer_feedback" class="composer" aria-label="Optional feedback about the conversation">
   <h2>Optional feedback about this conversation</h2><p>Would you like to tell us whether the questions were clear, repetitive, helpful or difficult to answer? This does not change your interview answers or result.</p>
   <label for="reviewer-feedback">Your feedback (optional)</label><textarea id="reviewer-feedback" v-model="feedbackDraft" class="input" rows="3" maxlength="1200" />
   <div class="row"><button class="btn accent" :disabled="working" @click="submitFeedback">{{ feedbackDraft.trim() ? 'Send feedback' : 'Skip feedback' }}</button></div>
  </section>
  <p v-if="ended && chat?.reviewer_feedback" role="status">{{ chat.reviewer_feedback.provided ? 'Thank you. Your optional feedback is stored separately from the readiness evidence.' : 'Optional feedback skipped.' }}</p>
  <p v-if="working" role="status" aria-live="polite">{{ longWait ? 'This is taking longer than usual. Your response is still being processed.' : 'Preparing your response…' }}</p>
  <p class="sr-only" role="status" aria-live="polite">{{ notice }}</p>
  <details v-if="session" class="sra-disclosure"><summary>Download a copy</summary><p>This downloads the screened conversation so far, including partial results and any unresolved review.</p><div class="row"><button class="btn secondary" :disabled="working" @click="flow.act('export', { format:'json' })">Download JSON</button><button class="btn secondary" :disabled="working" @click="flow.act('export', { format:'jsonl' })">Download JSONL</button></div></details>
  </template>
  <dialog ref="endDialog" aria-labelledby="chat-end-title"><h2 id="chat-end-title">End this temporary session?</h2><p>Download a copy first if you want to keep it. Ending clears the server session.</p><div class="row"><button class="btn secondary" @click="endDialog.close()">Keep talking</button><button class="btn secondary" :disabled="ending" @click="endSession">End session</button></div></dialog>
 </article>
</template>
<style scoped>
.chat{height:calc(100dvh - 10rem);display:flex;flex-direction:column;min-height:28rem;max-width:56rem!important;padding:1rem!important}.chat>header h1{font-size:1.4rem}.chat>header p{font-size:.85rem;color:var(--c-muted)}.messages{flex:1;min-height:8rem;overflow-y:auto;overscroll-behavior:contain;padding:.25rem .75rem!important}.messages li{max-width:90%;width:fit-content;border:0!important;line-height:1.6}.messages .assistant{background:transparent!important;margin-right:2rem}.messages .respondent{margin-left:auto!important;border:0!important;background:var(--c-surface,#eef4f5)!important}.composer{position:sticky;bottom:0;background:var(--c-bg,#fff);padding:.6rem;border:1px solid var(--line,#ccc);border-radius:1rem}.composer textarea{min-height:2.8rem!important;max-height:12rem;resize:none}.composer label{font-size:.85rem}.composer button{justify-self:end!important}.sra-disclosure{font-size:.85rem;margin:.25rem 0}.chat>section:not(.introduction),.chat>details{max-height:35dvh;overflow-y:auto}.chat .introduction{overflow-y:auto}.chat>form{flex-shrink:0}@media(max-width:600px){.chat{height:calc(100dvh - 8.5rem);padding:.5rem!important}.messages{padding:0!important}.messages li{max-width:96%;margin:.5rem 0!important}.messages .assistant{margin-right:.5rem}}

.introduction p{white-space:pre-wrap}.introduction .row{margin-top:1.25rem}.answer-suggestions{margin:.5rem 0}.answer-options{min-width:0;display:grid;gap:.75rem;padding:1rem;margin:.5rem 0;border:1px solid var(--line,#ccc);border-radius:.75rem}.answer-option{display:flex;align-items:flex-start;gap:.75rem;padding:.85rem;border:1px solid var(--line,#ccc);border-radius:.5rem;cursor:pointer}.answer-option.selected{border-color:var(--c-accent,#20706b);background:var(--c-surface,#f4f6fa)}.answer-option span{min-width:0}.option-description{display:block;margin-top:.35rem;font-size:.95em;line-height:1.5}.answer-option input{flex-shrink:0;margin-top:.25rem}.answer-options legend{font-weight:600}.question-feedback{margin-top:.75rem;padding-top:.5rem;border-top:1px solid var(--line,#ccc)}.question-feedback summary{cursor:pointer;color:var(--c-muted,#555)}.question-feedback textarea{display:block;width:100%;margin:.5rem 0}.chat{overflow-wrap:anywhere;max-width:48rem;padding:1.25rem;margin:auto}.chat h1{font-size:clamp(1.65rem,5vw,2.3rem)}.messages{list-style:none;padding:0}.messages li{padding:1rem;margin:1rem 0;border-radius:.75rem;background:var(--c-surface,#f4f6fa);border:1px solid var(--line,#ccc)}.messages .respondent{margin-left:1rem;border-left:4px solid var(--c-accent,#20706b)}.messages p,blockquote{white-space:pre-wrap;overflow-wrap:anywhere}.chat .btn{max-width:100%;white-space:normal;overflow-wrap:anywhere;height:auto;min-height:var(--h);padding-block:.5rem}.composer{display:grid;gap:.5rem}.composer textarea{width:100%;min-height:7rem}.composer button{justify-self:start}.chat button:focus-visible,.chat summary:focus-visible,.chat textarea:focus-visible{outline:3px solid #007d80;outline-offset:3px}.row{flex-wrap:wrap}dialog{max-width:min(32rem,95vw)}
</style>
