<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AccessGate from '@/components/AccessGate.vue'
import { useAssessment } from '@/composables/useAssessment'
const emit=defineEmits(['session-change'])
const props = defineProps({ developer: Boolean })
const partnerReview = import.meta.env?.VITE_PARTNER_REVIEW === '1'
const reviewerTools=ref(false), pendingSend=ref(false), restartDialog=ref(null), composerInput=ref(null)
const flow = useAssessment({ mode: 'chat', depth: 'short', assisted: new URLSearchParams(location.search).get('assisted') === '1' })
const { session, boot, operation, working, inferenceStatus, expired, ended: sessionEnded } = flow
defineExpose({refreshSession:()=>flow.act('refresh')})
const chat = computed(() => session.value?.chat)
const draft = ref(''), feedbackDraft = ref(''), questionFeedbackDrafts = ref({}), notice = ref(''), endDialog = ref(null), ending = ref(false)
const ended = computed(() => chat.value?.stage === 'ended')
const introducedSession = ref(null), conversationStart = ref(null)
const introduction = computed(() => chat.value?.messages.find((m) => m.act === 'introduction'))
const showIntroduction = computed(() => introduction.value && !sessionEnded.value
 && introducedSession.value !== session.value?.id && !chat.value.messages.some((m) => m.role === 'respondent'))
const conversationMessages = computed(() => chat.value?.messages.filter((m) => m.act !== 'introduction') || [])
const assessmentResultMessage = computed(() => [...conversationMessages.value].reverse()
 .find((message) => ['result_review', 'assessment_gap'].includes(message.act)))
const supportingPassages = computed(() => {
 const result=chat.value?.suggestion
 if (result?.status !== 'suggested' || !result.level) return []
 const byId=new Map((chat.value?.messages || []).map((message)=>[message.id,message]))
 return (result.citations || []).slice(0,4).flatMap((citation)=>{
  const source=byId.get(citation.evidence_id)
  if (!source || source.role !== 'respondent' || source.active === false) return []
  const question=byId.get(source.in_reply_to)
  return [{id:source.id,text:source.text,question:question?.role==='assistant'?question.text:''}]
 })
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
const longWait = ref(false)
let longWaitTimer = null
watch(working, (busy) => {
 clearTimeout(longWaitTimer); longWait.value = false
 if (busy) longWaitTimer = setTimeout(() => { longWait.value = true }, 30000)
})
onBeforeUnmount(() => clearTimeout(longWaitTimer))
async function beginConversation() {
 introducedSession.value = session.value.id
 await nextTick()
 conversationStart.value?.focus()
}
async function send() {
 if (!draft.value.trim() || working.value) return
 const submitted = draft.value
 pendingSend.value=true
 const ok = await flow.act('chat_message', { text: submitted })
 pendingSend.value=false
 if (ok && !session.value?.preview && draft.value === submitted) draft.value = ''
 await nextTick(); composerInput.value?.focus(); if(composerInput.value) composerInput.value.style.height='auto'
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
 return (props.developer || partnerReview) && reviewerTools.value && message?.role === 'assistant' && message.act !== 'introduction' && message.text?.includes('?')
}
async function submitQuestionFeedback(message) {
 const number = questionNumber(message), text = questionFeedbackDrafts.value[message.id]?.trim()
 if (!number || !text || working.value) return
 const ok = await flow.act('chat_question_feedback', { question_number: number, text })
 if (ok) notice.value = 'Question feedback saved separately from your answer and readiness result.'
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
async function save() {
 const ok = await flow.act('export', { format: 'jsonl' })
 notice.value = ok ? 'JSONL copy downloaded. The interview remains open.' : 'The copy could not be downloaded. Please try again.'
}
async function conclude() {
 endDialog.value.close()
 await flow.act('chat_message', { text: 'stop' })
}
async function restart() {
 restartDialog.value.close()
 const ok = session.value ? await flow.reset() : await flow.act('new')
 if (ok) { draft.value = ''; introducedSession.value = null }
}
onMounted(start)
</script>

<template>
 <AccessGate v-if="boot.error.value?.status === 403" @ready="start" />
 <article class="chat wrap" data-testid="chat-conversation">
  <header><nav class="session-controls" aria-label="Session controls"><button class="btn secondary sm" :disabled="!session" @click="restartDialog.showModal()">Restart</button><button class="btn secondary sm" :disabled="!session" @click="endDialog.showModal()">End</button><button class="btn secondary sm" :disabled="!session || working" @click="save">Save</button></nav><h1>Let's talk about drones</h1><p>AI-assisted conversation · your experience and what matters to you</p></header>
  <section v-if="showIntroduction" class="introduction" aria-labelledby="chat-welcome-title" data-testid="chat-introduction">
   <h2 id="chat-welcome-title">Before we begin</h2>
   <details><summary>Full introduction and processing notice</summary><p>{{ introduction.text }}</p></details>
   <p>This AI-assisted research conversation explores healthcare drone deliveries and what matters to you. You can ask questions, decline to answer, pause or leave at any time. Please avoid names, private addresses and sensitive details. Interpretations and results are provisional.</p>
   <p v-if="operation.error.value" role="alert">{{ operation.error.value.userMessage }}</p>
   <RouterLink to="/privacy">Full privacy and retention details</RouterLink>
   <div class="row"><button class="btn accent" :disabled="working" @click="beginConversation">Continue to the conversation</button></div>
  </section>
  <template v-else>
  <div ref="conversationStart" class="conversation-scroll" tabindex="0" aria-label="Conversation history">
  <p v-if="inferenceStatus?.mode === 'on_demand'" role="status">
   <template v-if="inferenceStatus.state === 'loading'">Preparing your response…</template>
   <template v-else-if="inferenceStatus.state === 'unavailable'">I could not prepare a response just now. Your earlier answers are safe; please try again shortly.</template>
   <template v-else></template>
  </p>
  <p v-if="chat?.completion?.partial" role="status">This is a partial interview. Unexplored or uncertain points do not automatically lower readiness.</p>
  <p v-if="chat?.completion?.evidence_sufficiency === 'unassessed'" role="status">This interview ended without a readiness assessment.</p>
  <details class="sra-disclosure"><summary>Privacy, help and conversation options</summary>
   <p>Please avoid names, contact details and sensitive information. This AI-assisted research prototype screens messages before processing. Your words are self-reports; generated interpretations and results are provisional.</p>
   <p v-if="chat?.retention === 'authorised_browser_until_expiry'">Committed progress is retained until expiry. Refresh can resume it in this browser; closing the browser may lose ownership access. Save a JSONL copy to keep it. You can delete the conversation or download a copy. Nothing here enables training.</p>
   <p v-else>Progress is temporary unless server persistence is configured. Browser restart resume is not guaranteed. Save a JSONL copy to keep your committed conversation. Nothing here enables training.</p>
   <p>You can type “I don't know”, “skip this question”, “stop”, “simplify”, “go back”, “keep it short”, “more detail”, or ask to change topic. You do not need to remember commands; ordinary language is welcome. To see two alternative wordings, ask “show two ways of asking that”. English is the tested language.</p>
   <p v-if="chat?.assisted">Facilitator mode: type the respondent's own words. Do not supply answers for them. This assistance is recorded in the report.</p>
   <label v-if="developer || partnerReview"><input v-model="reviewerTools" type="checkbox" /> Show optional question-review tools</label>
   <RouterLink to="/privacy">Full privacy and retention details</RouterLink>

  </details>
  <p v-if="sessionEnded" role="status">Your temporary session has ended. Downloaded copies remain with you.</p>
  <p v-if="boot.state.value === 'loading'" role="status">Opening the conversation…</p>
  <div v-if="boot.error.value" role="alert"><p>{{ boot.error.value.userMessage }}</p><button class="btn secondary" @click="start">Retry opening</button></div>
  <div v-if="expired" role="status"><p>Your temporary interview session has expired. Start a new conversation to continue.</p><button class="btn secondary" :disabled="working" @click="flow.act('new')">Start a new interview</button></div>
  <div v-if="operation.error.value" role="alert"><p>{{ operation.error.value.userMessage }} Earlier answers are retained.</p><button class="btn secondary" :disabled="working" @click="session?.retry_draft ? flow.retry() : flow.act('refresh')">{{ session?.retry_draft ? 'Retry this response' : 'Refresh conversation' }}</button></div>
  <div v-if="session?.retry_draft && !operation.error.value && !working" role="status">
   <p>The last reply was interrupted. You can retry the saved message or type a new one.</p>
   <button class="btn secondary" @click="flow.retry()">Retry saved message</button>
  </div>
  <ol v-if="chat" class="messages" aria-label="Conversation">
   <li v-for="message in conversationMessages" :key="message.id" :class="message.role">
    <span class="sr-only">{{ message.role === 'assistant' ? 'AI assistant' : 'You' }}</span>
  <section v-if="chat?.suggestion && message.id === assessmentResultMessage?.id" aria-label="Assessment result"><h2>{{ chat.suggestion.level ? 'Provisional result' : 'Assessment result' }}</h2><p v-if="chat.suggestion.level"><b>Provisional {{ {citizen:'CRL',organisational:'ORL',technical:'TRL'}[chat.profile] }} {{ chat.suggestion.level }} · {{ chat.suggestion.anchor?.label }}</b></p><template v-else-if="chat.suggestion.model_estimate"><p><b>Unvalidated model estimate: {{ chat.suggestion.model_estimate.profile_code }} {{ chat.suggestion.model_estimate.level }} · {{ chat.suggestion.model_estimate.anchor_label }}</b></p><p>This is not a validated readiness result. Please use the registered scale and your own review; this estimate is not treated as an accepted assessment.</p></template><p v-else-if="chat.suggestion.status === 'unavailable'">The assessment could not be completed because of a processing or permission problem. This is not a finding about readiness.</p><p v-else>No provisional number is shown because the interview did not establish enough reliable, relevant evidence for a defensible readiness level.</p><template v-if="chat.suggestion.level"><p>{{ chat.suggestion.explanation }}</p><p v-if="chat.suggestion.boundary">{{ chat.suggestion.boundary }}</p><p v-if="chat.suggestion.gaps?.length"><b>Important uncertainty:</b> {{ chat.suggestion.gaps.join(' ') }}</p><details v-if="supportingPassages.length"><summary>Why this result?</summary><article v-for="passage in supportingPassages" :key="passage.id"><p v-if="passage.question" class="muted">{{ passage.question }}</p><blockquote>{{ passage.text }}</blockquote></article></details></template></section>
    <p>{{ message.text }}</p>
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
  <section v-if="chat?.initial_suggestion" aria-label="Initial provisional result"><h2>Initial result · review pending</h2><p>{{ chat.initial_suggestion.level ? `Initial provisional level ${chat.initial_suggestion.level}` : 'The initial result was an abstention.' }}</p><p>{{ chat.initial_suggestion.explanation }}</p><p>Additional information has been recorded separately. This has not been reassessed.</p></section>
  <section v-if="chat?.participant_review" aria-label="Your review"><h2>Your review</h2><p>{{ chat.participant_review.text }}</p><p>{{ chat.participant_review.status === 'agreed' ? 'You explicitly agreed with the provisional result.' : chat.participant_review.status === 'completed_without_numeric_result' ? 'Completed without a numeric result.' : 'Review pending. Your view and additional evidence are recorded separately; the initial result is unchanged.' }}</p></section>
  <div v-if="session?.preview" class="alert" data-testid="chat-cleaned-preview"><h2>Check the cleaned message</h2><p>Some private details were removed. Use this only if it still says what you meant.</p><p>{{ session.preview.fields.text }}</p><div class="row"><button class="btn secondary" :disabled="working" @click="confirmCleaned">Use cleaned message</button><button class="btn secondary" :disabled="working" @click="flow.act('discard_preview')">Return to editing</button></div></div>
  <p v-if="working" role="status">{{ longWait ? 'Your response is still being prepared…' : 'AI assistant is preparing a reply…' }}</p>
  </div>
  <form v-if="chat && !ended && !session.preview" class="composer" @submit.prevent="send">
   <label for="chat-message">Your message</label><textarea id="chat-message" ref="composerInput" placeholder="Write your message..." v-model="draft" @keydown="composerKey" @input="grow" class="input" rows="1" maxlength="1800" aria-describedby="chat-hint" />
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

  <p class="notice" role="status" aria-live="polite">{{ notice }}</p>

  </template>
  <dialog ref="restartDialog" aria-labelledby="restart-title"><h2 id="restart-title">Restart the conversation?</h2><p>This clears your conversation and assessment progress. Save a copy first if you want to keep it.</p><div class="row"><button class="btn secondary" :disabled="working" @click="save">Save a copy</button><button class="btn secondary" @click="restartDialog.close()">Cancel</button><button class="btn secondary" @click="restart">Restart</button></div></dialog>
  <dialog ref="endDialog" aria-labelledby="chat-end-title"><h2 id="chat-end-title">End the conversation?</h2><p>Conclude to retain your partial or complete record. Withdraw to delete this server session. Downloaded copies remain with you.</p><p v-if="working">A reply is pending. You can withdraw now, or close this page and return to the committed interview while retention permits.</p><div class="row"><button class="btn secondary" @click="endDialog.close()">Keep talking</button><button class="btn secondary" :disabled="working || ended" @click="conclude">Conclude interview</button><button class="btn secondary" @click="endSession">Withdraw and delete</button></div></dialog>
 </article>
</template>
<style scoped>
.chat{display:flex;flex-direction:column;height:calc(100dvh - 11rem);min-height:26rem;max-width:56rem;margin:auto;padding:var(--sp4);overflow-wrap:anywhere;gap:var(--sp2)}
.chat header h1{font-size:var(--fs-h2);margin:0}.chat header p,.t-small{color:var(--c-slate);font-size:var(--fs-caption)}
.session-controls{display:flex;justify-content:flex-end;gap:var(--sp2);margin-bottom:var(--sp2)}
.conversation-scroll{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:var(--sp2)}
.messages{list-style:none;padding:0;margin:0}.messages>li{width:fit-content;max-width:90%;padding:var(--sp4);margin:var(--sp3) 0;border-radius:var(--r-lg);line-height:1.6}.messages>.respondent{margin-left:auto;background:var(--c-a50)}
.messages p,blockquote,.introduction p{white-space:pre-wrap}.sra-disclosure{font-size:var(--fs-caption);margin-bottom:var(--sp3)}
.composer{flex-shrink:0;display:grid;grid-template-columns:1fr auto;gap:var(--sp2);padding:var(--sp3);border:var(--bw) solid var(--c-light);border-radius:var(--r-lg);background:var(--c-surface)}
.composer label,.composer .t-small{grid-column:1/-1}.composer textarea{width:100%;min-height:2.5rem;max-height:11rem;resize:none}.composer button{align-self:end;grid-column:2;grid-row:2}.composer textarea{grid-column:1;grid-row:2}.composer .t-small{grid-row:3}.introduction{overflow-y:auto}.row{display:flex;flex-wrap:wrap;gap:var(--sp2)}
.chat .btn{min-height:2.5rem;white-space:normal}.notice{font-size:var(--fs-caption);margin:0}.notice:empty{display:none}dialog{max-width:min(32rem,94vw);border:var(--bw) solid var(--c-light);border-radius:var(--r-lg);padding:var(--sp6)}
.chat :is(button,summary,textarea,a,[tabindex]):focus-visible{outline:var(--ring) solid var(--c-azure);outline-offset:var(--sp1)}
@media(max-width:600px){.chat{padding:var(--sp2);height:calc(100dvh - 13rem)}.messages>li{max-width:96%;padding:var(--sp3)}.session-controls{justify-content:flex-end}.chat header h1{font-size:1.35rem}}
</style>
