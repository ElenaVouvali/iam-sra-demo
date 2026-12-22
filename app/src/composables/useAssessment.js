import { ref, shallowRef, computed, onBeforeUnmount } from 'vue'
import { api, ApiError } from '@/api'
import { useAsync } from './useAsync'
const TOOL = 'sra-assessment'
const pause = (signal) => new Promise((resolve, reject) => {
  const abort = () => { clearTimeout(timer); reject(new DOMException('Cancelled', 'AbortError')) }
  const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve() }, 600)
  signal.addEventListener('abort', abort, { once: true })
  if (signal.aborted) abort()
})

/** Controller state and CSRF remain in memory; the HttpOnly cookie owns the server session. */
export function useAssessment(options = {}) {
  const session = shallowRef(null)
  const capabilities = shallowRef(null)
  const expired = ref(false)
  const ended = ref(false)
  const jobStatus = ref('')
  const inferenceStatus = shallowRef(null)
  const saveState = ref('saved')
  let inferenceTimer = null, inferenceRequest = null
  let csrf = ''
  let active = true
  let epoch = 0
  let logicalAction = null
  let pendingOperation = null, bootstrapPromise = null
  const operationKind = ref('')
  const accept = (value, signal, mine) => {
    if (!active || signal.aborted || mine !== epoch) return
    if (!session.value || value.id !== session.value.id || value.version >= session.value.version) session.value = value
  }
  async function read(signal, mine) {
    if (!session.value) return
    try {
      const result = await api(TOOL, `/v1/sessions/${session.value.id}`, { signal })
      accept(result.session, signal, mine)
      return result.session
    } catch (error) {
      if (error.status === 410 || error.status === 404) {
        if (!signal.aborted && mine === epoch) { session.value = null; expired.value = true }
      }
      throw error
    }
  }
  async function poll(job, signal, mine) {
    while (!signal.aborted && active && mine === epoch) {
      const { job: result } = await api(TOOL, `/v1/jobs/${job}`, { signal })
      if (signal.aborted || mine !== epoch) return
      jobStatus.value = result.status
      if (['completed', 'failed', 'cancelled'].includes(result.status)) {
        await read(signal, mine)
        if (result.error) throw new ApiError(result.error.message, { code: result.error.code, retryable: result.error.retryable, status: 503 })
        return result
      }
      await pause(signal)
    }
  }
  async function refreshInferenceStatus() {
    if (!active || inferenceRequest || inferenceStatus.value?.mode !== 'on_demand') return
    const controller = new AbortController()
    inferenceRequest = controller
    try {
      const data = await api(TOOL, '/v1/inference-status', { signal: controller.signal })
      if (active && !controller.signal.aborted) inferenceStatus.value = data.inference
    } catch { /* Read-only status polling never submits/retries an answer or wakes the GPU. */ }
    finally { if (inferenceRequest === controller) inferenceRequest = null }
  }
  const boot = useAsync(async (signal) => {
    const mine = ++epoch
    const data = await api(TOOL, '/v1/capabilities', { signal })
    if (!active || signal.aborted || mine !== epoch) return
    csrf = data.csrf_token
    capabilities.value = data
    inferenceStatus.value = data.inference || null
    if (data.inference?.mode === 'on_demand' && !inferenceTimer) {
      inferenceTimer = setInterval(refreshInferenceStatus, 3000)
    }
    const last = options.studioPreview?.sessionId
      ? { id: options.studioPreview.sessionId }
      : options.studioPreview ? null : data.sessions.filter((s) => (s.mode || 'legacy') === (options.mode || 'legacy')).at(-1)
    if (last) {
      const result = await api(TOOL, `/v1/sessions/${last.id}`, { signal })
      accept(result.session, signal, mine)
    } else if (options.studioPreview) {
      const { session } = await api(TOOL, '/v1/studio/previews', {
        method: 'POST',
        body: options.studioPreview.profile
          ? { version: options.studioPreview.version, profile: options.studioPreview.profile }
          : { version: options.studioPreview.version },
        headers: { Authorization: `Bearer ${options.studioPreview.token}`, 'X-CSRF-Token': csrf },
        signal,
      })
      accept(session, signal, mine)
    }
    return data
  })
  const operation = useAsync(async (signal, kind, data = {}) => {
    const mine = epoch
    const headers = { 'X-CSRF-Token': csrf }
    try {
      if (kind === 'new') {
        const result = options.studioPreview
          ? await api(TOOL, '/v1/studio/previews', { method: 'POST',
            body: options.studioPreview.profile
              ? { version: options.studioPreview.version, profile: options.studioPreview.profile }
              : { version: options.studioPreview.version },
            headers: { ...headers, Authorization: `Bearer ${options.studioPreview.token}` }, signal })
          : await api(TOOL, '/v1/sessions', { method: 'POST', body: options, headers, signal })
        if (mine === epoch && !signal.aborted) { expired.value = false; ended.value = false; logicalAction=null;saveState.value='saved' }
        accept(result.session, signal, mine)
      } else if (kind === 'refresh') {
        const current = await read(signal, mine)
        if (current?.busy_job) await poll(current.busy_job, signal, mine)
      } else if (kind === 'end') {
        const current = session.value
        await api(TOOL, `/v1/sessions/${current.id}`, { method: 'DELETE', headers: { ...headers, 'X-Session-Version': String(current.version) }, signal })
        if (!signal.aborted && mine === epoch) { session.value = null; ended.value = true;logicalAction=null;saveState.value='saved' }
      } else if (kind === 'export') {
        const latest=await read(signal,mine)
        if(!latest || latest.busy_job || latest.retry_draft) throw new ApiError('Wait until the latest response is reconciled before downloading.',{code:'session_busy',status:409})
        const response = await api(TOOL, `/v1/sessions/${session.value.id}/export`, { query: { format: data.format }, raw: true, signal })
        const blob = await response.blob()
        if (signal.aborted || mine !== epoch || !active) return
        const url = URL.createObjectURL(blob)
        const link = document.createElement('a')
        link.href = url; link.download = `iam-sra2.${data.format}`; link.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
      } else {
        // Keep one logical identity while the outcome of an answer/feedback
        // request is uncertain. Server receipts deduplicate an accepted retry.
        const current = session.value
        const replaySafe = ['chat_message','chat_question_feedback'].includes(kind)
        const same = logicalAction && logicalAction.session_id===current?.id
          && logicalAction.action===kind && JSON.stringify(logicalAction.data)===JSON.stringify(data)
        const requestId = replaySafe && same ? logicalAction.request_id : crypto.randomUUID()
        const expectedVersion = replaySafe && same ? logicalAction.expected_version : current.version
        if(replaySafe && !same) logicalAction={session_id:current.id,action:kind,data:structuredClone(data),request_id:requestId,expected_version:expectedVersion,before_message_ids:new Set(current.chat?.messages?.map(row=>row.id)||[])}
        if(kind==='chat_message') saveState.value='sending'
        if(kind==='chat_question_feedback') saveState.value='sending'
        const body = { action: kind, data, expected_version: expectedVersion, request_id: requestId }
        const result = await api(TOOL, `/v1/sessions/${current.id}/actions`, { method: 'POST', body, headers, signal })
        accept(result.session, signal, mine)
        if(kind==='chat_message') saveState.value=result.job_id || result.session?.busy_job ? 'accepted' : result.session?.preview ? 'uncertain' : 'saved'
        if (result.job_id) await poll(result.job_id, signal, mine)
        if(replaySafe){
          logicalAction=null
          if(kind==='chat_message'||kind==='chat_question_feedback')
            saveState.value=result.session?.preview?'uncertain':'saved'
        }
      }
      return true
    } catch (error) {
      if(['privacy','privacy_clarification'].includes(error?.code)){logicalAction=null;saveState.value='unsent'}
      if (!signal.aborted && mine === epoch && session.value) {
        try {
          const current=await read(signal,mine)
          if(logicalAction && current?.busy_job) {
            saveState.value='accepted'
            await poll(current.busy_job,signal,mine)
            logicalAction=null;saveState.value='saved';return true
          }
          else if(logicalAction && current?.retry_draft?.action===logicalAction.action) saveState.value='uncertain'
          else if(logicalAction && logicalAction.action==='chat_message'
            && !current?.retry_draft && current?.chat?.messages?.some((row)=>row.role==='respondent' && !logicalAction.before_message_ids.has(row.id) && row.text===logicalAction.data.text)){
            saveState.value='saved';logicalAction=null;return true
          } else if(logicalAction?.action==='chat_question_feedback' && current?.chat?.question_feedback?.[logicalAction.data.question_id]?.text===logicalAction.data.text){logicalAction=null;saveState.value='saved';return true
          } else if(logicalAction) saveState.value='uncertain'
        } catch { saveState.value='uncertain' }
        if(error?.code==='stale_action') {logicalAction=null;saveState.value='unsent'}
      }
      throw error
    } finally {
      if (mine === epoch && !signal.aborted) jobStatus.value = ''
    }
  }, { isEmpty: () => false })
  const working = computed(() => operation.state.value === 'loading' || Boolean(session.value?.busy_job))
  const allowed = (action) => Boolean(session.value?.allowed_actions.includes(action))
  async function initialize() {
    if(bootstrapPromise)return bootstrapPromise
    bootstrapPromise=(async()=>{
      await boot.run()
      if(session.value?.busy_job)await operation.run('refresh')
    })()
    try{return await bootstrapPromise}finally{bootstrapPromise=null}
  }
  async function act(action, data) {
    if (working.value && action !== 'reset' && action !== 'refresh' && action !== 'end') return
    operationKind.value=action
    const mine=operation.run(action,data)
    pendingOperation=mine
    try{return await mine}finally{if(pendingOperation===mine){pendingOperation=null;operationKind.value=''}}
  }
  async function waitForFeedback(){
    if(operationKind.value==='chat_question_feedback' && pendingOperation)await pendingOperation
  }
  async function reset() {
    logicalAction=null;saveState.value='saved'
    epoch++
    operation.reset()
    jobStatus.value = ''
    return operation.run('reset')
  }
  function retry() {
    const draft = session.value?.retry_draft
    if (draft && !session.value?.busy_job) {logicalAction=null;return act(draft.action, draft.data)}
    return act('refresh')
  }
  onBeforeUnmount(() => { clearInterval(inferenceTimer); inferenceRequest?.abort(); active = false; epoch++; csrf = ''; logicalAction=null; session.value = null; capabilities.value = null })
  return { session, capabilities, expired, ended, jobStatus, inferenceStatus, saveState, operationKind, waitForFeedback, boot, operation, working, allowed, initialize, act, reset, retry }
}
