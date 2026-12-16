<script setup>
import { onMounted, ref } from 'vue'
import { api } from '@/api'
const emit=defineEmits(['ready'])
const props=defineProps({externalError:{type:String,default:''}})
const credential=ref(''), error=ref(''), busy=ref(false)
const recoveryMode=new URLSearchParams(location.search).has('recover')
const checking=ref(recoveryMode)
// On a recovery URL, first try the existing same-origin owner cookie. This
// restores a previously claimed session after refresh without exposing the
// chat before authentication. An unclaimed incognito browser simply remains
// at the code gate; it must not make the chat page's ordinary unauthenticated
// bootstrap request in parallel with the code-based cookie bootstrap.
onMounted(async()=>{
 if(!recoveryMode)return
 try{await api('sra-assessment','/v1/capabilities');emit('ready',null)}
 catch(e){if(e.status!==403)error.value='The interview service could not be reached. Check your connection and try again.'}
 finally{checking.value=false}
})
async function unlock(){
 busy.value=true;error.value=''
 const supplied=credential.value
 try{await api('sra-assessment','/v1/capabilities',{headers:{Authorization:`Bearer ${supplied}`}});emit('ready',recoveryMode?supplied:null)}
 catch{error.value='Access could not be established. Check your operator-provided credential.'}
 finally{credential.value='';busy.value=false}
}
</script>
<template>
<section class="access-gate">
<h1>Private synthetic interview</h1>
<p>{{ recoveryMode ? 'Enter your private access code for this recovered interview. You can reuse it until it expires. Opening it in another browser moves access to that browser.' : 'Use the interview access credential supplied by your operator.' }} Never enter a provider API key here.</p>
<p v-if="checking" role="status">Checking this browser for an already opened interview…</p>
<form @submit.prevent="unlock">
<label for="interview-access">{{ recoveryMode ? 'Recovery code' : 'Interview access credential' }}</label>
<input id="interview-access" v-model="credential" type="password" autocomplete="off" :disabled="busy || checking" />
<button :disabled="busy || checking || !credential">Open interview</button>
</form>
<p v-if="error || externalError" role="alert">{{ error || externalError }}</p>
</section>
</template>
<style scoped>.access-gate{max-width:38rem;margin:2rem auto;padding:1rem}form{display:grid;gap:1rem}input{min-height:2.8rem}</style>
