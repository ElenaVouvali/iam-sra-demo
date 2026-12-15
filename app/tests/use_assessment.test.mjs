/** Actual composable/async controller with an offline API, never a model. */
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
import test from 'node:test'
import * as Vue from 'vue'
import {webcrypto} from 'node:crypto'
class ApiError extends Error{constructor(message,extra={}){super(message);Object.assign(this,extra)}get userMessage(){return this.message}}
const initial=()=>({id:'s1',version:1,mode:'chat',busy_job:null,allowed_actions:['chat_message'],chat:{messages:[{id:'m1',role:'assistant',text:'Question?'},{id:'m2',role:'respondent',text:'same answer'}]}})
async function flowFor(api){
 const context=vm.createContext({AbortController,DOMException,crypto:webcrypto,structuredClone,setTimeout,clearTimeout,setInterval,clearInterval,console})
 const vue=new vm.SyntheticModule(Object.keys(Vue),function(){for(const[k,v]of Object.entries(Vue))this.setExport(k,k==='onBeforeUnmount'?()=>{}:v)},{context})
 const apiModule=new vm.SyntheticModule(['api','ApiError','isAbort'],function(){this.setExport('api',api);this.setExport('ApiError',ApiError);this.setExport('isAbort',e=>e?.name==='AbortError')},{context})
 const asyncModule=new vm.SourceTextModule(readFileSync(new URL('../src/composables/useAsync.js',import.meta.url),'utf8'),{context})
 const module=new vm.SourceTextModule(readFileSync(new URL('../src/composables/useAssessment.js',import.meta.url),'utf8'),{context})
 await asyncModule.link(name=>name==='vue'?vue:apiModule)
 await module.link(name=>name==='vue'?vue:name==='@/api'?apiModule:asyncModule)
 await module.evaluate()
 return module.namespace.useAssessment({mode:'chat'})
}
function server(action){
 let state=initial();const posts=[];let capabilities=0
 const api=async(_tool,path,options={})=>{
  if(path==='/v1/capabilities'){capabilities++;return {csrf_token:'csrf',sessions:[{id:'s1',mode:'chat'}],inference:{mode:'offline'}}}
  if(path==='/v1/sessions/s1')return {session:structuredClone(state)}
  if(path==='/v1/sessions/s1/actions'){posts.push(options.body);return action({body:options.body,posts,state,set:s=>state=s})}
  if(path.startsWith('/v1/jobs/'))return {job:{status:'completed'}}
  throw Error('Unexpected offline route '+path)
 }
 return {api,posts,capabilities:()=>capabilities}
}
const committed=(state,text)=>({...state,version:state.version+1,chat:{messages:[...state.chat.messages,{id:'m3',role:'respondent',text},{id:'m4',role:'assistant',text:'Reply'}]}})
test('lost accepted response reconciles once rather than requiring another Send',async()=>{
 const s=server(({state,set,body})=>{set(committed(state,body.data.text));throw new ApiError('offline network interruption',{status:0})})
 const f=await flowFor(s.api);await f.initialize()
 assert.equal(await f.act('chat_message',{text:'same answer'}),true)
 assert.equal(s.posts.length,1);assert.equal(f.saveState.value,'saved');assert.equal(f.operation.error.value,null)
})
test('failed unaccepted request reuses logical ID and version; old identical text is not acceptance',async()=>{
 const s=server(({posts,state,body,set})=>{if(posts.length===1)throw new ApiError('offline',{status:0});set(committed(state,body.data.text));return {session:committed(state,body.data.text)}})
 const f=await flowFor(s.api);await f.initialize()
 assert.equal(await f.act('chat_message',{text:'same answer'}),undefined)
 await f.act('chat_message',{text:'same answer'})
 assert.equal(s.posts[0].request_id,s.posts[1].request_id)
 assert.equal(s.posts[0].expected_version,s.posts[1].expected_version)
})
test('double click submits a single action',async()=>{
 let release;const barrier=new Promise(resolve=>release=resolve)
 const s=server(async({state,body})=>{await barrier;return {session:committed(state,body.data.text)}})
 const f=await flowFor(s.api);await f.initialize()
 const first=f.act('chat_message',{text:'one answer'});await f.act('chat_message',{text:'one answer'})
 assert.equal(s.posts.length,1);release();await first
})
test('concurrent bootstrap coalesces, and an active job restores without POST',async()=>{
 let reads=0,boots=0
 const f=await flowFor(async(_t,path)=>{
  if(path==='/v1/capabilities'){boots++;return {csrf_token:'csrf',sessions:[{id:'s1',mode:'chat'}]}}
  if(path==='/v1/sessions/s1'){reads++;return {session:{...initial(),busy_job:reads<3?'j1':null}}}
  if(path==='/v1/jobs/j1')return {job:{status:'completed'}}
  throw Error('No action submission allowed')
 })
 await Promise.all([f.initialize(),f.initialize()]);assert.equal(boots,1);assert.equal(f.session.value.busy_job,null)
})
test('expired session is explicit and invalid authentication does not auto-loop',async()=>{
 let expired=false
 const s=server(()=>{});const f=await flowFor((...args)=>{if(expired && args[1]==='/v1/sessions/s1')throw new ApiError('expired',{status:410});return s.api(...args)})
 await f.initialize();expired=true;await f.act('refresh');assert.equal(f.expired.value,true);assert.equal(f.session.value,null)
 let attempts=0;const denied=await flowFor(()=>{attempts++;throw new ApiError('Access required',{status:403})})
 await denied.initialize();assert.equal(attempts,1);assert.equal(denied.boot.error.value.status,403)
})
test('version conflict resets identity for a deliberate new submission',async()=>{
 const s=server(({posts,state,body})=>{if(posts.length===1)throw new ApiError('stale',{code:'stale_action',status:409});return {session:committed(state,body.data.text)}})
 const f=await flowFor(s.api);await f.initialize();await f.act('chat_message',{text:'answer'});await f.act('chat_message',{text:'answer'})
 assert.notEqual(s.posts[0].request_id,s.posts[1].request_id)
})
test('private rejection is unsent and never replayed as an uncertain logical action',async()=>{
 const s=server(()=>{throw new ApiError('Describe generally',{code:'privacy_clarification',status:422})})
 const f=await flowFor(s.api);await f.initialize();await f.act('chat_message',{text:'fictional protected content'});assert.equal(f.saveState.value,'unsent')
 await f.act('chat_message',{text:'general content'});assert.notEqual(s.posts[0].request_id,s.posts[1].request_id)
})

test('lost accepted pending job is polled without another action',async()=>{
 let state=initial(),posts=0,polls=0
 const f=await flowFor(async(_t,path,options={})=>{
  if(path==='/v1/capabilities')return {csrf_token:'csrf',sessions:[{id:'s1',mode:'chat'}]}
  if(path==='/v1/sessions/s1')return {session:structuredClone(state)}
  if(path.endsWith('/actions')){posts++;state={...committed(state,options.body.data.text),busy_job:'lost-job'};throw new ApiError('lost',{status:0})}
  if(path==='/v1/jobs/lost-job'){polls++;state={...state,busy_job:null};return {job:{status:'completed'}}}
 })
 await f.initialize();assert.equal(await f.act('chat_message',{text:'accepted'}),true)
 assert.equal(posts,1);assert.equal(polls,1);assert.equal(f.operation.error.value,null)
})
test('provider failure keeps the accepted original and offers screened retry recovery',async()=>{
 let state=initial(),posts=0
 const f=await flowFor(async(_t,path,options={})=>{
  if(path==='/v1/capabilities')return {csrf_token:'csrf',sessions:[{id:'s1',mode:'chat'}]}
  if(path==='/v1/sessions/s1')return {session:structuredClone(state)}
  if(path.endsWith('/actions')){posts++;state={...committed(state,options.body.data.text),busy_job:'failed-job'};return {session:state,job_id:'failed-job'}}
  if(path==='/v1/jobs/failed-job'){state={...state,busy_job:null,retry_draft:{action:'chat_message',data:{text:'accepted'}}};return {job:{status:'failed',error:{code:'transport',message:'Temporary response failure.',retryable:true}}}}
 })
 await f.initialize();assert.equal(await f.act('chat_message',{text:'accepted'}),undefined)
 assert.equal(posts,1);assert.equal(f.session.value.retry_draft.data.text,'accepted')
 assert.equal(f.operation.error.value.code,'transport')
 assert.equal(f.session.value.chat.messages.filter(row=>row.text==='accepted').length,1)
})
