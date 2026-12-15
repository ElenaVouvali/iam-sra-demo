<script setup>
import { ref } from 'vue'
import { api } from '@/api'
const emit=defineEmits(['ready'])
const credential=ref(''), error=ref(''), busy=ref(false)
const recoveryMode=new URLSearchParams(location.search).has('recover')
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
<p>{{ recoveryMode ? 'Enter your private, single-use recovery code. It opens only your recovered interview.' : 'Use the interview access credential supplied by your operator.' }} Never enter a provider API key here.</p>
<form @submit.prevent="unlock">
<label for="interview-access">{{ recoveryMode ? 'Recovery code' : 'Interview access credential' }}</label>
<input id="interview-access" v-model="credential" type="password" autocomplete="off" />
<button :disabled="busy || !credential">Open interview</button>
</form>
<p v-if="error" role="alert">{{ error }}</p>
</section>
</template>
<style scoped>.access-gate{max-width:38rem;margin:2rem auto;padding:1rem}form{display:grid;gap:1rem}input{min-height:2.8rem}</style>
