/** Offline Firefox: real Vue/composable, intercepted API. No inference. */
import assert from 'node:assert/strict'
import puppeteer from 'puppeteer-core'
const base=process.env.BASE
if(!base?.startsWith('http://127.0.0.1:'))throw Error('Use an isolated loopback fixture server')
const browser=await puppeteer.launch({browser:'firefox',executablePath:'/usr/bin/firefox',headless:true})
let state={id:'offline-candidate',version:1,mode:'chat',busy_job:null,preview:null,allowed_actions:['chat_message','chat_question_feedback'],chat:{stage:'conversation',profile:'organisational',response_options:[],completion:{},question_feedback:{},messages:[{id:'m1',role:'respondent',text:'An organisational perspective.'},{id:'m2',role:'assistant',act:'natural_reply',text:'What was your unit involved in?',question_feedback_eligible:true,question_feedback_number:1}]}}
let submissions=0,feedbackWrites=0,boots=0,navigations=0,jobPolls=0,lost=true
try{
 const page=await browser.newPage();try{await page.setViewport({width:1280,height:900})}catch(error){if(!String(error).includes('setScreenOrientationOverride'))throw error}
 page.on('request',request=>{if(request.isNavigationRequest()&&request.frame()===page.mainFrame())navigations++})
 await page.exposeFunction('__offlineCandidateApi',async(path,body)=>{
  const respond=(value,status=200)=>({body:value,status})
  if(path.endsWith('/v1/capabilities')){boots++;return respond({csrf_token:'offline-csrf',sessions:[{id:state.id,mode:'chat'}],inference:{mode:'offline'}})}
  if(path.endsWith(`/sessions/${state.id}`))return respond({session:state})
  if(path.includes('/v1/jobs/')){jobPolls++;state={...state,busy_job:null};return respond({job:{status:'completed'}})}
  if(path.endsWith('/actions')){
   const action=JSON.parse(body)
   if(action.action==='chat_question_feedback'){
    feedbackWrites++;await new Promise(r=>setTimeout(r,500))
    return respond({error:{code:'transport',message:'Feedback is temporarily unavailable.'}},503)
   }
   assert.equal(action.action,'chat_message')
   const text=action.data.text
   if(text.includes('@'))return respond({error:{code:'privacy_clarification',message:'Your message was not sent. Please describe this without private details.'}},422)
   submissions++
   state={...state,version:state.version+1,chat:{...state.chat,messages:[...state.chat.messages,{id:'m3',role:'respondent',text},{id:'m4',role:'assistant',act:'natural_reply',text:'Do you mean the Italian planning term, or something different?',question_feedback_eligible:true,question_feedback_number:2}]}}
   if(lost){lost=false;return {lost:true}}
   return respond({session:state})
  }
  throw Error('Unexpected mocked route '+path)
 })
 await page.evaluateOnNewDocument(()=>{
  const real=window.fetch.bind(window)
  window.fetch=async(url,options={})=>{
   const path=new URL(url,location.href).pathname
   if(!path.startsWith('/api/sra-assessment/'))return real(url,options)
   const result=await window.__offlineCandidateApi(path,options.body||'')
   if(result.lost)throw new TypeError('Simulated lost accepted response')
   return new Response(JSON.stringify(result.body),{status:result.status,headers:{'Content-Type':'application/json'}})
  }
 })
 await page.goto(base+'/chat',{waitUntil:'networkidle0'})
 await page.waitForSelector('#chat-message')
 await page.type('.feedback-editor','A fictional researcher comment.')
 await page.type('#chat-message','do you know what PUMPS is?')
 await page.click('.composer button')
 await page.waitForFunction(()=>[...document.querySelectorAll('.messages .respondent')].some(n=>n.textContent.includes('PUMPS')))
 await page.waitForFunction(()=>document.querySelector('#chat-message')?.value==='')
 assert.equal(submissions,1,'Lost response must reconcile without a second accepted submission')
 assert.equal(await page.$$eval('.messages .respondent',rows=>rows.filter(n=>n.textContent.includes('PUMPS')).length),1)
 assert.equal(await page.$('[data-testid="chat-cleaned-preview"]'),null)
 await new Promise(r=>setTimeout(r,1000));assert.equal(feedbackWrites,1,'Failed feedback must not auto-loop or block the answer')
 assert.equal(navigations,1);assert.equal(boots,1)
 await page.type('#chat-message','Email me at alice@example.org')
 await page.click('.composer button')
 await page.waitForFunction(()=>document.querySelector('#chat-message')?.value==='')
 assert.equal(submissions,1,'Rejected private content must not advance the conversation')
 assert.equal(await page.$('[data-testid="chat-cleaned-preview"]'),null)
 assert.equal(await page.evaluate(()=>JSON.stringify(localStorage).includes('alice@example.org')),false)
 state={...state,busy_job:'offline-active-job'}
 await page.reload({waitUntil:'networkidle0'})
 await page.waitForSelector('#chat-message')
 for(let i=0;i<30 && !jobPolls;i++)await new Promise(r=>setTimeout(r,100))
 await new Promise(r=>setTimeout(r,1000))
 assert.equal(navigations,2,'Only the deliberate refresh may navigate')
 assert.equal(boots,2,'Refresh restores once, without repeated bootstrap')
 assert.equal(jobPolls,1,'An active inference job should be resumed once')
 assert.equal(submissions,1,'Polling/restoration must not resubmit a message')
 console.log('PASS real Firefox: first-click Send with failed feedback, lost accepted response, PUMPS preservation, private rejection, active-job refresh, no automatic reload loop; zero hosted requests.')
}finally{await browser.close()}
