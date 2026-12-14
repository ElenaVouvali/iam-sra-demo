<script setup>
import { ref, computed } from 'vue'
import ChatConversation from './ChatConversation.vue'
import { api } from '@/api'
const conversation=ref(null)
const credential=ref(''), authenticated=ref(false), csrf=ref(''), sid=ref(''), trace=ref(null), selected=ref(null)
const category=ref('unknown'), note=ref(''), expected=ref(''), error=ref(''), replayResult=ref(null)
const categories=['unknown','routing','context','prompt','retrieval_corpus','retrieval_ranking','model_interpretation','grounding','validation','repair','state','scoring','transport','frontend']
const turn=computed(()=>trace.value?.turns.find(t=>t.turn_id===selected.value))
const headers=()=>({Authorization:`Bearer ${credential.value}`,'X-CSRF-Token':csrf.value})
async function login(){
 error.value=''
 try{
  const caps=await api('sra-assessment','/v1/capabilities');csrf.value=caps.csrf_token
  const status=await api('sra-assessment','/v1/dev/status',{headers:headers()})
  authenticated.value=status.enabled
  sid.value ||= status.sessions.at(-1)?.id || ''
  await refresh()
 }catch{credential.value='';authenticated.value=false;error.value='Developer access unavailable. Establish interview access first, then use the separate developer credential.'}
}
async function refresh(){
 if(!authenticated.value || !sid.value)return
 try{const data=await api('sra-assessment',`/v1/dev/sessions/${sid.value}/trace`,{headers:headers()});trace.value=data.trace;selected.value ||= data.trace.turns.at(-1)?.turn_id}
 catch{error.value='Trace unavailable, processing, expired, or not owned by this browser.'}
}
async function sessionChanged(value){sid.value=value.id || sid.value;if(!value.busy)await refresh()}
async function flag(){
 try{await api('sra-assessment',`/v1/dev/sessions/${sid.value}/notes`,{method:'POST',headers:headers(),body:{request_id:crypto.randomUUID(),turn_id:selected.value,category:category.value,text:note.value,expected:expected.value}});note.value='';expected.value='';await conversation.value?.refreshSession();await refresh()}
 catch{error.value='The note was not saved. Check privacy, ownership and processing status.'}
}
async function replay(){
 try{const data=await api('sra-assessment',`/v1/dev/sessions/${sid.value}/replay`,{method:'POST',headers:headers(),body:{turn_id:selected.value}});replayResult.value=data.replay}
 catch{error.value='Offline validation replay unavailable.'}
}
async function download(format){
 const data=await api('sra-assessment',`/v1/dev/sessions/${sid.value}/trace`,{headers:headers(),query:{format},raw:true})
 const url=URL.createObjectURL(await data.blob());const a=document.createElement('a');a.href=url;a.download=`synthetic-trace.${format==='markdown'?'md':'json'}`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
async function copyTurn() {
 try {
  await navigator.clipboard.writeText(JSON.stringify(turn.value, null, 2))
 } catch {
  error.value = 'Clipboard unavailable. Use the private JSON export instead.'
 }
}
function logout(){credential.value='';trace.value=null;authenticated.value=false}
</script>
<template>
<div class="developer-workspace">
<ChatConversation :developer="authenticated" ref="conversation" @session-change="sessionChanged" />
<aside aria-label="Developer inspector">
<h1>Developer inspector</h1>
<p>Observable execution artifacts, not internal model reasoning. Synthetic sessions only.</p>
<form v-if="!authenticated" @submit.prevent="login">
<label for="dev-access">Separate developer credential</label>
<input id="dev-access" v-model="credential" type="password" autocomplete="off" />
<button>Unlock inspector</button>
</form>
<template v-else>
<button @click="refresh">Refresh trace</button>
<button @click="logout">Lock inspector</button>
<p>Session {{ sid }}</p>
<label for="trace-turn">Turn</label>
<select id="trace-turn" v-model="selected">
<option v-for="t in trace?.turns || []" :key="t.turn_id" :value="t.turn_id">{{ t.turn_id }} · {{ t.outcome }} · {{ t.wall_seconds }} s</option>
</select>
<div v-if="turn">
<p>{{ turn.detail }} · {{ turn.counters }}</p>
<details v-for="event in turn.events" :key="event.event_id">
<summary>{{ event.event_id }} · {{ event.stage }} · {{ event.outcome }} · {{ event.offset_seconds }} s</summary>
<p>{{ event.reason }} · {{ event.content_status }}</p>
<pre>{{ JSON.stringify(event, null, 2) }}</pre>
</details>
<form @submit.prevent="flag">
<h2>Flag this turn</h2>
<label>Suspected component<select v-model="category">
<option v-for="c in categories" :key="c">{{ c }}</option>
</select>
</label>
<label>Observed issue<textarea v-model="note" maxlength="1200" />
</label>
<label>Expected behaviour<textarea v-model="expected" maxlength="1200" />
</label>
<button>Save separate developer note</button>
</form>
<button @click="copyTurn">Copy selected turn JSON</button>
<button @click="replay">Replay validation offline (no model call)</button>
<pre v-if="replayResult">{{ replayResult }}</pre>
</div>
<button @click="download('json')">Export private JSON</button>
<button @click="download('markdown')">Export private Markdown</button>
<details>
<summary>Saved developer notes</summary>
<pre>{{ trace?.notes }}</pre>
</details><details><summary>API attempts before a turn</summary><pre>{{ trace?.api_attempts }}</pre></details>
</template>
<p v-if="error" role="alert">{{ error }}</p>
</aside>
</div>
</template>
<style scoped>.developer-workspace{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:1rem}aside{height:calc(100dvh - 10rem);overflow:auto;padding:1rem;border-left:1px solid #bbb;overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.8rem}form{display:grid;gap:.5rem}input,select,textarea{width:100%;min-height:2.5rem}details{margin:.5rem 0}button{margin:.3rem}@media(max-width:900px){.developer-workspace{display:block}aside{height:auto;max-height:85dvh;border-left:0;border-top:1px solid #bbb}}</style>
