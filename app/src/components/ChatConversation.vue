<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AccessGate from '@/components/AccessGate.vue'
import { useAssessment } from '@/composables/useAssessment'
const emit=defineEmits(['session-change'])
const props = defineProps({ developer: Boolean, studioVersion: String, studioProfile: String, studioToken: String, studioSessionId: String })
const studioMode = computed(() => Boolean(props.studioToken && props.studioVersion))
const partnerReview = import.meta.env?.VITE_PARTNER_REVIEW === '1'
const reviewPanelOpen=ref(false), pendingSend=ref(false), restartDialog=ref(null), composerInput=ref(null)
const flow = useAssessment(studioMode.value
 ? { mode: 'chat', studioPreview: { version: props.studioVersion, profile: props.studioProfile || null, token: props.studioToken, sessionId: props.studioSessionId || null } }
 : { mode: 'chat', assisted: new URLSearchParams(location.search).get('assisted') === '1' })
const { session, capabilities, boot, operation, working, inferenceStatus, expired, ended: sessionEnded, saveState } = flow
defineExpose({refreshSession:()=>flow.act('refresh')})
const chat = computed(() => session.value?.chat)
const authenticated = computed(() => Boolean(capabilities.value) && boot.state.value === 'ready')
const isGreek = computed(() => chat.value?.language === 'el')
const draft = ref(''), questionFeedbackDrafts = ref({}), questionFeedbackState=ref({}), notice = ref('')
const feedbackSaving = computed(()=>working.value && flow.operationKind?.value==='chat_question_feedback')
const ended = computed(() => chat.value?.stage === 'ended')
const introducedSession = ref(null), conversationStart = ref(null)
const followingConversation=ref(true), showJumpLatest=ref(false)
const feedbackTimers=new Map()
const introduction = computed(() => chat.value?.messages.find((m) => m.act === 'introduction'))
const showIntroduction = computed(() => introduction.value && !sessionEnded.value
 && introducedSession.value !== session.value?.id && !chat.value.messages.some((m) => m.role === 'respondent'))
const conversationMessages = computed(() => chat.value?.messages.filter((m) => m.act !== 'introduction') || [])
function reviewable(message) {
 if(message?.role!=='assistant') return false
 if(message.question_feedback_eligible===true) return true
 if(['question','authored_fallback'].includes(message.act)) return true
 const promptActs=['natural_reply','result_review','assessment_gap','correction','review_addition',
  'review_clarification','scope_clarification','preference','summary','self_assessment_scale',
  'perspective','city_validation','explanation_permission']
 if(!promptActs.includes(message.act)) return false
 if(['self_assessment_scale','perspective','city_validation'].includes(message.act)) return true
 const text=String(message.text||'')
 return /[?;;]/.test(text) || /(?:^|[.!?]\s+)(?:please\s+)?(?:describe|explain|share|tell|say|choose|select|pick|identify|give|provide|add|write|name|list|rank|compare|elaborate|expand|consider)\b|\b(?:could|can|would)\s+you\b|\btell\s+me\b|\bgive\s+me\b|\blet\s+me\s+know\b|\b(?:what|which|who|where|when|how|why)\b/i.test(text)
}
const eligibleQuestions = computed(() => (chat.value?.messages || []).filter(reviewable).map((message,index)=>({
 ...message, question_number:index+1
})))
const latestQuestion = computed(() => eligibleQuestions.value.at(-1) || null)
const selectedQuestion = computed(() => eligibleQuestions.value.find(row=>row.id===selectedQuestionId.value) || null)
const selectedQuestionId=ref(null)
const selectedQuestionIndex = computed(() => eligibleQuestions.value.findIndex(row=>row.id===selectedQuestionId.value))
const selectedFeedback = computed(() => selectedQuestionId.value ? questionFeedbackDrafts.value[selectedQuestionId.value] ?? '' : '')
const selectedFeedbackState = computed(() => selectedQuestionId.value ? questionFeedbackState.value[selectedQuestionId.value] || 'saved' : 'saved')
const savedQuestionCount = computed(() => Object.values(chat.value?.question_feedback || {}).filter(row=>row?.text).length)
const unsavedFeedback = computed(() => Object.values(questionFeedbackState.value).some(state=>state==='dirty'||state==='pending'||state==='saving'))
const saveStatusText = computed(() => {
 if(expired.value) return 'Session expired'
 if(session.value?.preview) return 'Review the cleaned message before saving'
 if(operation.error.value) return session.value?.retry_draft ? 'Not saved — retry available' : 'Offline — changes pending'
 if(saveState.value==='sending') return 'Saving…'
 if(saveState.value==='accepted') return 'Answer received — preparing response'
 if(saveState.value==='uncertain') return 'Reconnecting…'
 if(working.value) return 'Saving…'
 if(draft.value.trim()) return 'Draft not sent'
 if(unsavedFeedback.value) return 'Feedback pending'
 return 'All changes saved'
})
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
watch(() => eligibleQuestions.value.map(row=>row.id).join(','), (value,previous='') => {
 for(const row of eligibleQuestions.value){
  if(!(row.id in questionFeedbackDrafts.value)) questionFeedbackDrafts.value[row.id]=chat.value?.question_feedback?.[row.id]?.text || ''
 }
 const oldLatest=previous.split(',').filter(Boolean).at(-1)
 if(latestQuestion.value && (!selectedQuestionId.value || selectedQuestionId.value===oldLatest)) selectedQuestionId.value=latestQuestion.value.id
},{immediate:true})
watch(() => chat.value?.question_feedback, (value={}) => {
 for(const [id,row] of Object.entries(value||{})){
  if(!(id in questionFeedbackDrafts.value)) questionFeedbackDrafts.value[id]=row?.text || ''
  questionFeedbackState.value[id]='saved'
 }
},{deep:true,immediate:true})
watch(() => chat.value?.messages.at(-1)?.id, async () => {
 await nextTick()
 if(followingConversation.value && conversationStart.value) conversationStart.value.scrollTop=conversationStart.value.scrollHeight
 showJumpLatest.value=!followingConversation.value
})
watch(working,(busy,wasBusy)=>{
 if(wasBusy && !busy && !pendingSend.value && !operation.error.value){
  for(const [id,state] of Object.entries(questionFeedbackState.value)) if(state==='pending') flushQuestionFeedback(id)
 }
})
watch(pendingSend,(busy)=>{if(!busy && !working.value && !operation.error.value)for(const [id,state] of Object.entries(questionFeedbackState.value))if(state==='pending')flushQuestionFeedback(id)})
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
onBeforeUnmount(() => {clearTimeout(longWaitTimer);for(const timer of feedbackTimers.values())clearTimeout(timer)})
async function beginConversation() {
 introducedSession.value = session.value.id
 await nextTick()
 conversationStart.value?.focus()
}
async function send() {
 if (!draft.value.trim() || pendingSend.value || (working.value && !feedbackSaving.value)) return
 const submitted=draft.value
 pendingSend.value=true
 try{
  if(feedbackSaving.value){notice.value='Your message is queued while the optional feedback save finishes.';await flow.waitForFeedback()}
  if(working.value)return
  const ok=await flow.act('chat_message',{text:submitted})
  const rejected=operation.error.value?.code==='privacy_clarification'
  if((rejected || (ok && !session.value?.preview)) && draft.value===submitted)draft.value=''
  notice.value=rejected?'Your message was not sent. Please describe it without private details.':ok?'Response ready below.':'Your draft is retained. Please check the error.'
 }finally{
  pendingSend.value=false
  await nextTick();composerInput.value?.focus();if(composerInput.value)composerInput.value.style.height='auto'
 }
}
function setQuestionFeedback(event){
 const id=selectedQuestionId.value
 if(!id)return
 questionFeedbackDrafts.value[id]=event.target.value
 questionFeedbackState.value[id]='dirty'
 const prior=feedbackTimers.get(id);if(prior)clearTimeout(prior)
 if(working.value){questionFeedbackState.value[id]='pending';return}
 feedbackTimers.set(id,setTimeout(()=>flushQuestionFeedback(id),850))
}
async function flushQuestionFeedback(id=selectedQuestionId.value){
 if(!id || !(id in questionFeedbackDrafts.value))return true
 const timer=feedbackTimers.get(id);if(timer)clearTimeout(timer);feedbackTimers.delete(id)
 const selected=eligibleQuestions.value.find(row=>row.id===id)
 if(!selected)return false
 if(working.value || pendingSend.value){questionFeedbackState.value[id]='pending';return false}
 const text=questionFeedbackDrafts.value[id]
 const saved=chat.value?.question_feedback?.[id]?.text || ''
 if(text===saved){questionFeedbackState.value[id]='saved';return true}
 questionFeedbackState.value[id]='saving'
 const ok=await flow.act('chat_question_feedback',{question_id:id,question_number:selected.question_number,text})
 if(ok && !session.value?.preview){questionFeedbackState.value[id]='saved';return true}
 if(operation.error.value?.code==='privacy_clarification')questionFeedbackDrafts.value[id]=''
 questionFeedbackState.value[id]='failed';return false
}
async function flushAllQuestionFeedback(){
 for(const [id,state] of Object.entries(questionFeedbackState.value))
  if((state==='dirty'||state==='pending'||state==='failed') && !await flushQuestionFeedback(id))return false
 return true
}
async function selectQuestion(id){
 const old=selectedQuestionId.value
 if(old && old!==id)await flushQuestionFeedback(old)
 selectedQuestionId.value=id
 reviewPanelOpen.value=true
}
function navigateQuestion(offset){
 const next=eligibleQuestions.value[selectedQuestionIndex.value+offset]
 if(next)selectQuestion(next.id)
}
async function jumpToLatest(){
 followingConversation.value=true;showJumpLatest.value=false
 await nextTick();if(conversationStart.value)conversationStart.value.scrollTop=conversationStart.value.scrollHeight
}
function conversationScrolled(){
 const el=conversationStart.value;if(!el)return
 followingConversation.value=el.scrollHeight-el.scrollTop-el.clientHeight<90
 showJumpLatest.value=!followingConversation.value
}
async function confirmCleaned() {
 const previewAction=session.value?.preview?.action
 const previewData=session.value?.preview?.data
 const ok = await flow.act('confirm_cleaned', { preview_id: session.value.preview.id })
 if(ok && !session.value?.preview){
  if(previewAction==='chat_message' && draft.value===previewData?.text)draft.value=''
  if(previewAction==='chat_question_feedback' && previewData?.question_id){
   const saved=chat.value?.question_feedback?.[previewData.question_id]?.text
   if(saved!==undefined){questionFeedbackDrafts.value[previewData.question_id]=saved;questionFeedbackState.value[previewData.question_id]='saved'}
  }
 }
}
async function start() {
 await flow.initialize()
 if (boot.state.value === 'ready' && !session.value) await flow.act('new')
}
async function endSession() {
 if(!window.confirm('Withdraw and delete this interview from the server? This cannot be undone.'))return
 const ok = await flow.act('end')
 if (ok) {
  draft.value = ''
  questionFeedbackDrafts.value={};questionFeedbackState.value={};selectedQuestionId.value=null
  for(const timer of feedbackTimers.values())clearTimeout(timer);feedbackTimers.clear()
  notice.value = 'This temporary session has ended. Downloaded copies remain with you.'
 }
}
async function save() {
 if(working.value){notice.value='Wait for the current response to finish before downloading the latest committed copy.';return}
 if(!await flushAllQuestionFeedback()){
  notice.value='The latest copy was not downloaded because question feedback is still unsaved.';return
 }
 if(operation.error.value){notice.value='The latest copy was not downloaded because the session could not be reconciled.';return}
 const ok = await flow.act('export', { format: 'jsonl' })
 const stage=chat.value?.stage
 const state=stage==='ended'?'The interview and review are complete.':stage==='assessment_pending'?'Assessment is pending.':stage==='review'?'The result is available for participant review.':stage==='paused'?'The interview is paused.':'The interview is ongoing.'
 notice.value = ok ? `JSONL copy downloaded. ${state}` : 'The copy could not be downloaded. Please try again.'
}
async function restart() {
 if(partnerReview && !await flushAllQuestionFeedback()){
  notice.value='The interview was not restarted because question feedback is still unsaved.';return
 }
 restartDialog.value.close()
 const ok = session.value ? await flow.reset() : await flow.act('new')
 if (ok) {
  draft.value = ''; introducedSession.value = null;selectedQuestionId.value=null
  questionFeedbackDrafts.value={};questionFeedbackState.value={};followingConversation.value=true
  for(const timer of feedbackTimers.values())clearTimeout(timer);feedbackTimers.clear()
 }
}
onMounted(start)
</script>

<template>
 <AccessGate v-if="!studioMode && !authenticated" :external-error="expired ? 'This interview has expired. Enter a valid access credential to continue.' : ''" @ready="start" />
 <article v-else class="chat-workspace" data-testid="chat-conversation">
  <header class="chat-topbar">
   <div><h1>Let's talk about drones</h1><p>AI-assisted conversation · your experience and what matters to you</p></div>
   <nav class="session-controls" aria-label="Session controls">
    <span class="save-status" role="status" aria-live="polite">{{ saveStatusText }}</span>
    <button v-if="partnerReview" class="btn secondary sm" type="button" :aria-expanded="reviewPanelOpen" @click="reviewPanelOpen=!reviewPanelOpen">{{ reviewPanelOpen ? 'Close feedback' : 'Feedback' }}</button>
    <button v-if="!studioMode" class="btn secondary sm" :disabled="!session || working" @click="save">Save copy</button>
   </nav>
  </header>
  <div class="chat-stage" :class="{'with-feedback':partnerReview && reviewPanelOpen}">
   <section class="chat-main">
    <section v-if="showIntroduction" class="introduction" aria-labelledby="chat-welcome-title" data-testid="chat-introduction">
     <h2 id="chat-welcome-title">Before we begin</h2>
     <p>This conversation explores societal readiness for healthcare drone services. The tool may suggest a provisional readiness level from your answers and invite you to review it. You may disagree, clarify, skip, pause or finish at any time. The interviewer adapts to your knowledge, priorities, experience and willingness to continue; no fixed question sequence is required.</p>
     <p v-if="operation.error.value" role="alert">{{ operation.error.value.userMessage }}</p>
     <RouterLink to="/privacy">Full privacy and retention details</RouterLink>
     <div class="row"><button class="btn accent" :disabled="working" @click="beginConversation">Continue to the conversation</button></div>
    </section>
    <template v-else>
     <div ref="conversationStart" class="conversation-scroll" tabindex="0" aria-label="Conversation history" @scroll.passive="conversationScrolled">
      <p v-if="inferenceStatus?.mode === 'on_demand'" role="status">
       <template v-if="inferenceStatus.state === 'loading'">Preparing your response…</template>
       <template v-else-if="inferenceStatus.state === 'unavailable'">I could not prepare a response just now. Your earlier answers are safe; please try again shortly.</template>
      </p>
      <p v-if="chat?.completion?.partial" role="status">This is a partial interview. Unexplored or uncertain points do not automatically lower readiness.</p>
      <p v-if="chat?.completion?.evidence_sufficiency === 'unassessed'" role="status">This interview ended without a readiness assessment.</p>
      <details class="sra-disclosure"><summary>Privacy, help and conversation options</summary>
       <p>Please avoid names, contact details and sensitive information. This AI-assisted research prototype screens messages before processing. Your words are self-reports; generated interpretations and results are provisional.</p>
       <p v-if="chat?.retention === 'authorised_browser_until_expiry'">Your progress is automatically saved after each accepted message and retained until this session expires. Refresh can resume it while the session remains valid. Save copy downloads a JSONL record; conclude keeps the record, while withdraw deletes the server session. Nothing here enables training.</p>
       <p v-else>Progress is temporary unless server persistence is configured. The latest committed progress is automatically saved; browser restart resume is not guaranteed. Save copy downloads a JSONL record. Concluding keeps the record; withdrawing deletes the server session.</p>
       <p>You can write naturally, ask for clarification, skip, pause, finish, or withdraw. You do not need to remember commands. For privacy, do not include names, contact details or sensitive information.</p>
       <button class="btn secondary sm" type="button" @click="restartDialog.showModal()">Start a new interview</button>
       <button class="btn secondary sm" type="button" @click="endSession">Withdraw and delete this interview</button>
       <p v-if="chat?.assisted">Facilitator mode: type the respondent's own words. Do not supply answers for them. This assistance is recorded in the report.</p>
       <RouterLink to="/privacy">Full privacy and retention details</RouterLink>
      </details>
      <p v-if="sessionEnded" role="status">Your temporary session has ended. Downloaded copies remain with you.</p>
      <p v-if="boot.state.value === 'loading'" role="status">Opening the conversation…</p>
      <div v-if="boot.error.value" role="alert"><p>{{ boot.error.value.userMessage }}</p><button class="btn secondary" @click="start">Retry opening</button></div>
      <div v-if="expired" role="status"><p>Your temporary interview session has expired. Start a new conversation to continue.</p><button class="btn secondary" :disabled="working" @click="flow.act('new')">Start a new interview</button></div>
      <div v-if="operation.error.value" role="alert"><p>{{ operation.error.value.userMessage }} Earlier answers are retained.</p><button class="btn secondary" :disabled="working" @click="session?.retry_draft ? flow.retry() : flow.act('refresh')">{{ session?.retry_draft ? 'Retry this response' : 'Refresh conversation' }}</button></div>
      <div v-if="session?.retry_draft && !operation.error.value && !working" role="status"><p>The last reply was interrupted. Your accepted message is retained; choose when to retry it.</p><button class="btn secondary" @click="flow.retry()">Retry saved message</button></div>
      <ol v-if="chat" class="messages" aria-label="Conversation">
       <li v-for="message in conversationMessages" :key="message.id" :class="message.role" :data-message-id="message.id">
        <span class="sr-only">{{ message.role === 'assistant' ? 'AI assistant' : 'You' }}</span>
        <section v-if="chat?.suggestion && message.id === assessmentResultMessage?.id" class="assessment-result" aria-label="Assessment result">
         <h2>{{ chat.suggestion.level ? (isGreek ? 'Προσωρινό αποτέλεσμα' : 'Provisional result') : (isGreek ? 'Αποτέλεσμα αξιολόγησης' : 'Assessment result') }}</h2>
         <p v-if="chat.suggestion.level"><b>{{ isGreek ? `Το προσωρινό σας επίπεδο ετοιμότητας είναι ${chat.suggestion.level} — ${chat.suggestion.anchor?.label}` : `Your provisional readiness level is ${chat.suggestion.level} — ${chat.suggestion.anchor?.label}` }}</b></p>
         <template v-else-if="chat.suggestion.model_estimate"><p><b>Unvalidated model estimate: {{ chat.suggestion.model_estimate.profile_code }} {{ chat.suggestion.model_estimate.level }} · {{ chat.suggestion.model_estimate.anchor_label }}</b></p><p>This estimate is not a validated readiness result and is not treated as an accepted assessment.</p><p>You may share your own perceived level separately, remain unsure, or finish here.</p></template>
         <p v-else-if="chat.suggestion.status === 'unavailable'">The assessment could not be completed because of a processing or permission problem. This is not a finding about readiness.</p>
         <p v-else>{{ isGreek ? 'Δεν εμφανίζεται προσωρινός αριθμός, επειδή η συζήτηση δεν τεκμηρίωσε αρκετά αξιόπιστα και σχετικά στοιχεία για ένα υπερασπίσιμο επίπεδο ετοιμότητας.' : 'No provisional number is shown because the interview did not establish enough reliable, relevant evidence for a defensible readiness level.' }}</p>
         <template v-if="chat.suggestion.level"><p>{{ chat.suggestion.explanation }}</p><p v-if="chat.suggestion.boundary">{{ chat.suggestion.boundary }}</p><p v-if="chat.suggestion.gaps?.length"><b>Important uncertainty:</b> {{ chat.suggestion.gaps.join(' ') }}</p>
          <details v-if="supportingPassages.length"><summary>{{ isGreek ? 'Γιατί αυτό το αποτέλεσμα;' : 'Why this result?' }}</summary><article v-for="passage in supportingPassages" :key="passage.id"><p v-if="passage.question" class="muted">{{ passage.question }}</p><blockquote>{{ passage.text }}</blockquote></article></details>
          <p v-if="chat.self_assessment_available" class="assessment-instruction">{{ isGreek ? 'Συμφωνείτε με αυτό το επίπεδο ετοιμότητας; Αν διαφωνείτε, πείτε μου ποιο επίπεδο περιγράφει καλύτερα την κατάστασή σας και γιατί. Μπορείτε επίσης να κάνετε μια ερώτηση ή να πείτε ότι δεν είστε σίγουροι.' : 'Do you agree with this readiness level? If you disagree, tell me which level better reflects your situation and why. You can also ask a question or say you are unsure.' }}</p>
          <details v-if="chat.scale" class="full-scale"><summary>{{ isGreek ? 'Δείτε ολόκληρη την κλίμακα ετοιμότητας' : 'View the full readiness scale' }}</summary><ol><li v-for="anchor in chat.scale.anchors" :key="anchor.level"><b>{{ anchor.level }} · {{ anchor.label }}</b><p>{{ anchor.description }}</p></li></ol></details>
         </template>
         <p v-if="!chat.suggestion.level && chat.suggestion.status==='abstained'" class="assessment-instruction">{{ isGreek ? 'Θα θέλατε να συνεχίσουμε λίγο ακόμη συζητώντας το σημείο που περιγράφεται παραπάνω; Μπορείτε επίσης να μοιραστείτε χωριστά τη δική σας εκτίμηση, να δηλώσετε αβεβαιότητα ή να ολοκληρώσετε εδώ.' : 'Would you be comfortable continuing with a little more discussion of the point described above? You may also share your own perceived level separately, remain unsure, or finish here.' }}</p>
         <details v-if="!chat.suggestion.level && chat.scale" class="full-scale"><summary>{{ isGreek ? 'Δείτε ολόκληρη την κλίμακα ετοιμότητας' : 'View the full readiness scale' }}</summary><ol><li v-for="anchor in chat.scale.anchors" :key="anchor.level"><b>{{ anchor.level }} · {{ anchor.label }}</b><p>{{ anchor.description }}</p></li></ol></details>
        </section>
        <p v-if="!(['result_review','assessment_gap'].includes(message.act) && chat?.suggestion)">{{ message.text }}</p>
        <p v-if="message.resource?.id === 'easa_basics'"><a :href="message.resource.url" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">{{ message.resource.label }}</a></p>
        <button v-if="partnerReview && reviewable(message)" class="review-message-button" type="button" @click="selectQuestion(message.id)">{{ selectedQuestionId===message.id ? 'Selected for feedback' : `Review question ${message.question_feedback_number || eligibleQuestions.findIndex(row=>row.id===message.id)+1}` }}</button>
        <details v-if="(message.scale || chat?.scale) && ['scale_disclosure', 'methodology', 'self_assessment_scale'].includes(message.act)" class="full-scale" aria-label="Scale disclosure"><summary>View the full readiness scale</summary><ol><li v-for="anchor in (message.scale || chat.scale).anchors" :key="anchor.level"><b>{{ anchor.level }} · {{ anchor.label }}</b><p>{{ anchor.description }}</p></li></ol></details>
       </li>
       <li v-if="pendingSend" class="respondent" role="status">{{ feedbackSaving ? 'Your message is queued while feedback finishes…' : saveState==='accepted' ? 'Answer accepted · preparing a reply…' : 'Sending your message…' }}</li>
      </ol>
      <section v-if="chat?.pending_comparison" aria-label="Optional wording preference"><p v-for="(variant, index) in chat.pending_comparison.variants" :key="variant.response_id"><b>{{ index + 1 }}.</b> {{ variant.text }}</p></section>
      <section v-if="chat?.initial_suggestion" aria-label="Initial provisional result"><h2>Initial result · reassessment not performed</h2><p>{{ chat.initial_suggestion.level ? `Initial provisional level ${chat.initial_suggestion.level}` : 'The initial result was an abstention.' }}</p><p>{{ chat.initial_suggestion.explanation }}</p><p>Additional information has been recorded separately. This has not been reassessed.</p></section>
      <section v-if="chat?.participant_review" aria-label="Your review"><h2>Your review</h2><p>{{ chat.participant_review.text }}</p><p v-if="chat.participant_review.status==='agreed'">You agreed with the provisional result.</p><p v-else-if="['completed_without_numeric_result','comment_recorded_without_numeric_result'].includes(chat.participant_review.status)">Your review is recorded; no numerical result was available and no numerical self-assessment was recorded.</p><p v-else-if="chat.participant_review.status==='pending_after_new_evidence'">Your additional information is recorded. The original result is preserved and has not been reassessed.</p><p v-else>Your self-assessment and comments are recorded separately from the model's provisional result.</p></section>
      <div v-if="session?.preview" class="alert" data-testid="chat-cleaned-preview"><h2>Check the cleaned message</h2><p>Some private details were removed. Use this only if it still says what you meant.</p><p>{{ session.preview.fields.text }}</p><div class="row"><button class="btn secondary" :disabled="working" @click="confirmCleaned">Use cleaned message</button><button class="btn secondary" :disabled="working" @click="flow.act('discard_preview')">Return to editing</button></div></div>
      <p v-if="working && !feedbackSaving" role="status">{{ longWait ? 'Your response is still being prepared…' : 'AI assistant is preparing a reply…' }}</p>
     </div>
     <button v-if="showJumpLatest && !showIntroduction" class="jump-latest" @click="jumpToLatest">Jump to latest</button>
     <form v-if="chat && !ended && !session.preview" class="composer" @submit.prevent="send">
      <label for="chat-message">Your message</label><textarea id="chat-message" ref="composerInput" placeholder="Write your message..." v-model="draft" @keydown="composerKey" @input="grow" class="input" rows="1" maxlength="1800" aria-describedby="chat-hint" />
      <p id="chat-hint" class="t-small">Write in your own words or ask a question. Enter sends; Shift+Enter adds a new line.</p><button class="btn accent" :disabled="pendingSend || (working && !feedbackSaving) || !draft.trim()">Send</button>
     </form>
     <p v-if="notice" class="notice" role="status" aria-live="polite">{{ notice }}</p>
    </template>
   </section>
   <aside v-if="partnerReview && reviewPanelOpen" class="question-feedback-panel" aria-labelledby="feedback-panel-title">
    <header><div><h2 id="feedback-panel-title">Question feedback</h2><p>{{ savedQuestionCount }} of {{ eligibleQuestions.length }} questions reviewed</p></div><button class="panel-close" type="button" aria-label="Hide question feedback" @click="reviewPanelOpen=false">×</button></header>
    <label for="feedback-question-select">Choose a question</label>
    <select id="feedback-question-select" :value="selectedQuestionId || ''" @change="selectQuestion($event.target.value)">
     <option v-if="!eligibleQuestions.length" value="">Questions will appear here</option>
     <option v-for="question in eligibleQuestions" :key="question.id" :value="question.id">Question {{ question.question_number }} · {{ question.text.slice(0,72) }}{{ question.text.length>72?'…':'' }}</option>
    </select>
    <template v-if="selectedQuestion">
     <p class="feedback-question-number">Question {{ selectedQuestion.question_number }}</p>
     <blockquote class="feedback-question-text">{{ selectedQuestion.text }}</blockquote>
     <label :for="`question-feedback-${selectedQuestion.id}`">Optional feedback about this question (not your interview answer)</label>
     <textarea :id="`question-feedback-${selectedQuestion.id}`" class="input feedback-editor" rows="8" maxlength="1200" :value="selectedFeedback" @input="setQuestionFeedback" @blur="flushQuestionFeedback(selectedQuestion.id)" placeholder="Was it clear, relevant, or repetitive?" />
     <p class="feedback-status" role="status" aria-live="polite">{{ selectedFeedbackState==='saving' ? 'Saving…' : ['pending','dirty','failed'].includes(selectedFeedbackState) ? 'Not saved yet' : chat?.question_feedback?.[selectedQuestion.id] ? 'Saved · separate from readiness evidence' : 'No feedback saved' }}</p>
     <button v-if="['pending','failed'].includes(selectedFeedbackState) && !working" class="btn secondary sm" type="button" @click="flushQuestionFeedback(selectedQuestion.id)">Retry feedback save</button>
     <div class="feedback-navigation"><button class="btn secondary sm" :disabled="selectedQuestionIndex<=0" @click="navigateQuestion(-1)">Previous</button><button class="btn secondary sm" :disabled="selectedQuestionIndex<0 || selectedQuestionIndex>=eligibleQuestions.length-1" @click="navigateQuestion(1)">Next</button></div>
     <button v-if="latestQuestion && selectedQuestion.id!==latestQuestion.id" class="latest-question" @click="selectQuestion(latestQuestion.id)">Return to latest question</button>
    </template>
    <p v-else class="feedback-empty">The interviewer's questions will be available here for comments.</p>
    <p class="feedback-separation">Comments are saved separately and are never used as interview evidence or in readiness scoring.</p>
   </aside>
  </div>
  <dialog ref="restartDialog" aria-labelledby="restart-title"><h2 id="restart-title">Restart the conversation?</h2><p>This clears your conversation and assessment progress. Save a copy first if you want to keep it.</p><div class="row"><button class="btn secondary" :disabled="working" @click="save">Save a copy</button><button class="btn secondary" @click="restartDialog.close()">Cancel</button><button class="btn secondary" @click="restart">Restart</button></div></dialog>
 </article>
</template>
<style scoped>
.chat-workspace{display:flex;flex-direction:column;width:100%;height:100%;min-height:0;min-width:0;margin:0;padding:clamp(.5rem,1.3vw,1.25rem);gap:var(--sp2);overflow:hidden}
.chat-topbar{display:flex;align-items:center;justify-content:space-between;gap:var(--sp3);flex:0 0 auto;min-width:0}
.chat-topbar h1{font-size:var(--fs-h2);margin:0}.chat-topbar p,.t-small{color:var(--c-slate);font-size:var(--fs-caption);margin-block:.15rem}
.session-controls{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:var(--sp2)}
.save-status{font-size:var(--fs-caption);color:var(--c-slate);white-space:nowrap;margin-inline-end:var(--sp2)}
.chat-stage{display:grid;grid-template-columns:minmax(0,1fr);flex:1;min-width:0;min-height:0;gap:var(--sp3)}
.chat-stage.with-feedback{grid-template-columns:minmax(0,7fr) minmax(18rem,3fr)}
.chat-main{display:flex;flex-direction:column;min-width:0;min-height:0;overflow:hidden}
.conversation-scroll{flex:1;min-height:0;min-width:0;overflow-y:auto;overscroll-behavior:contain;padding:var(--sp2) clamp(.25rem,1vw,.8rem);scrollbar-gutter:stable}
.messages{list-style:none;padding:0;margin:0}.messages>li{width:fit-content;max-width:min(78ch,94%);padding:var(--sp3) var(--sp4);margin:var(--sp3) 0;border-radius:var(--r-lg);line-height:1.65;overflow-wrap:anywhere}.messages>.respondent{margin-left:auto;background:var(--c-a50)}
.messages p,blockquote,.introduction p{white-space:pre-wrap}.sra-disclosure{font-size:var(--fs-caption);margin-bottom:var(--sp3)}
.composer{flex:0 0 auto;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:var(--sp2);padding:var(--sp3);border:var(--bw) solid var(--c-light);border-radius:var(--r-lg);background:var(--c-surface);box-shadow:var(--sh-sm)}
.composer label,.composer .t-small{grid-column:1/-1}.composer textarea{width:100%;min-height:2.8rem;max-height:11rem;resize:vertical}.composer button{align-self:end;grid-column:2;grid-row:2}.composer textarea{grid-column:1;grid-row:2}.composer .t-small{grid-row:3}.introduction{overflow-y:auto;max-width:68rem;padding:clamp(1rem,3vw,3rem)}.row{display:flex;flex-wrap:wrap;gap:var(--sp2)}
.chat-workspace .btn{min-height:2.5rem;white-space:normal}.notice{font-size:var(--fs-caption);margin:0}.notice:empty{display:none}.chat-workspace dialog{max-width:min(32rem,94vw);border:var(--bw) solid var(--c-light);border-radius:var(--r-lg);padding:var(--sp6)}
.chat-workspace :is(button,summary,textarea,a,select,[tabindex]):focus-visible{outline:var(--ring) solid var(--c-azure);outline-offset:var(--sp1)}
.question-feedback-panel{display:flex;flex-direction:column;gap:var(--sp3);min-width:0;min-height:0;overflow:auto;padding:var(--sp4);border:var(--bw) solid var(--c-a100);border-radius:var(--r-lg);background:var(--c-surface)}
.question-feedback-panel>header{display:flex;justify-content:space-between;align-items:flex-start;gap:var(--sp2)}.question-feedback-panel h2{font-size:var(--fs-card);margin:0}.question-feedback-panel header p,.feedback-status,.feedback-separation{font-size:var(--fs-caption);color:var(--c-slate);margin:0}
.question-feedback-panel label{font-size:var(--fs-caption);font-weight:600}.question-feedback-panel select,.feedback-editor{width:100%;min-width:0}.question-feedback-panel select{min-height:2.5rem;padding:var(--sp2);border:var(--bw) solid var(--c-light);border-radius:var(--r-sm);background:var(--c-surface);color:inherit}
.feedback-question-number{font-size:var(--fs-caption);font-weight:600;color:var(--c-slate);margin:0}.feedback-question-text{margin:0;padding:var(--sp3);border-inline-start:.2rem solid var(--c-coral);background:var(--c-a50);white-space:pre-wrap;overflow-wrap:anywhere}
.feedback-editor{min-height:9rem;max-height:35vh;resize:vertical}.feedback-navigation{display:flex;justify-content:space-between;gap:var(--sp2)}.latest-question,.panel-close,.review-message-button,.jump-latest{border:0;background:transparent;color:var(--c-azure);text-decoration:underline;text-underline-offset:.15em;cursor:pointer}.panel-close{font-size:1.5rem;line-height:1}.review-message-button{font-size:var(--fs-caption);padding:0}.messages>li.assistant .review-message-button{display:block;margin-top:var(--sp2)}.jump-latest{position:absolute;z-index:2;bottom:7.5rem;left:calc(35% - 3rem);padding:var(--sp2) var(--sp3);border-radius:var(--r-lg);background:var(--c-surface);box-shadow:var(--sh-sm)}
.assessment-result{padding:var(--sp4);border:var(--bw) solid var(--c-a100);border-radius:var(--r-lg);background:var(--c-a50)}.assessment-result h2{font-size:var(--fs-card);margin-block-start:0}.assessment-result details{margin-block:var(--sp3)}.assessment-result blockquote{margin:var(--sp2) 0;padding-inline-start:var(--sp3);border-inline-start:.15rem solid var(--c-coral)}.assessment-instruction{font-weight:500}.assessment-result+ p{margin-block-start:0}.feedback-empty{color:var(--c-slate)}
@media(max-width:820px){.chat-stage.with-feedback{position:relative;grid-template-columns:minmax(0,1fr)}.question-feedback-panel{position:absolute;z-index:4;left:var(--sp2);right:var(--sp2);bottom:calc(var(--sp2) + 5.5rem);max-height:min(42dvh,26rem);box-shadow:var(--sh-sm)}.chat-topbar{align-items:flex-start}.chat-topbar h1{font-size:1.3rem}.chat-workspace{padding:var(--sp2)}.messages>li{max-width:96%}.jump-latest{left:50%;transform:translateX(-50%)}}
@media(max-width:520px){.chat-topbar{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--sp2)}.session-controls{justify-content:flex-start}.save-status{flex-basis:100%}.session-controls .btn{min-height:2.2rem;padding-inline:var(--sp2)}.question-feedback-panel{max-height:38dvh;padding:var(--sp3);bottom:calc(var(--sp2) + 5rem)}.feedback-editor{min-height:5rem}.messages>li{padding:var(--sp3)}.composer{padding:var(--sp2)}.composer textarea{max-height:8rem}.introduction{padding:var(--sp3)}}
</style>
