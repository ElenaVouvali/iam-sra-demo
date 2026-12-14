/** Real Firefox layout/interaction checks against the isolated production build.
 * API calls are intercepted with synthetic session data; no model or backend is used.
 */
import assert from 'node:assert/strict'
import puppeteer from 'puppeteer-core'
import { mkdirSync } from 'node:fs'

const base=(process.env.BASE||'http://127.0.0.1:14173').replace(/\/$/,'')
const shots=process.env.SHOTS||'/tmp/iam-sra-partner-review-shots'
mkdirSync(shots,{recursive:true})
const session={id:'synthetic-browser-session',version:0,mode:'chat',busy_job:null,retry_draft:null,preview:null,
 retention:'authorised_browser_until_expiry',allowed_actions:['chat_message','chat_question_feedback','reset'],
 chat:{stage:'conversation',profile:'citizen',depth:'short',messages:[
  {id:'m1',role:'assistant',act:'introduction',text:'Synthetic AI interview introduction.'},
  {id:'m2',role:'respondent',text:'I am answering as a citizen.'},
  {id:'m3',role:'assistant',act:'question',text:'What matters most to you about this service?',question_feedback_eligible:true,question_feedback_number:1},
 ],question_feedback:{},response_options:[],completion:{},suggestion:null,participant_review:null,scale:null,summary:[],
 reviewer_feedback:null,self_assessment_available:false}}
const browser=await puppeteer.launch({browser:'firefox',executablePath:process.env.FIREFOX||'/usr/bin/firefox',headless:true})
async function viewport(page,width,height){
 try{await page.setViewport({width,height})}
 catch(error){if(!String(error?.message).includes('emulation.setScreenOrientationOverride'))throw error}
}
try{
 const page=await browser.newPage()
 await page.setRequestInterception(true)
 let feedbackWrites=0
 page.on('request',async request=>{
  const url=new URL(request.url())
  const path=url.pathname
  if(!path.startsWith('/api/sra-assessment/'))return request.continue()
  const respond=(body,status=200)=>request.respond({status,contentType:'application/json',body:JSON.stringify(body)})
  if(path.endsWith('/v1/capabilities'))return respond({csrf_token:'synthetic-csrf',sessions:[{id:session.id,mode:'chat'}],inference:{mode:'offline'}})
  if(path.endsWith(`/v1/sessions/${session.id}`)&&request.method()==='GET')return respond({session})
  if(path.endsWith(`/v1/sessions/${session.id}/actions`)&&request.method()==='POST'){
   feedbackWrites++
   session.chat.question_feedback.m3={question_number:1,text:'Clear question, useful opening.',provided:true,evidence:false,readiness_evidence:false,training_eligible:false}
   session.version++
   return respond({session})
  }
  return respond({error:{code:'not_found',message:'No mock route.'}},404)
 })
 const errors=[]
 page.on('pageerror',error=>errors.push(error.message))
 await viewport(page,1440,900)
 await page.goto(`${base}/chat`,{waitUntil:'networkidle0',timeout:30000})
 await page.waitForSelector('#chat-message')
 await page.waitForSelector('.question-feedback-panel')
 const input=await page.$('#question-feedback-m3')
 assert.ok(input,'partner feedback editor should be open by default')
 await input.type('Clear question, useful opening.')
 await new Promise(resolve=>setTimeout(resolve,1100))
 assert.equal(feedbackWrites,1,'debounced feedback should be sent once')
 assert.match(await page.$eval('.feedback-status',el=>el.textContent),/Saved/)
 for(const [width,height] of [[1440,900],[1280,720],[1024,768],[768,900],[390,844],[360,800]]){
  await viewport(page,width,height);await new Promise(resolve=>setTimeout(resolve,120))
  const layout=await page.evaluate(()=>{
   const stage=document.querySelector('.chat-stage'),main=document.querySelector('.chat-main'),scroll=document.querySelector('.conversation-scroll'),panel=document.querySelector('.question-feedback-panel'),composer=document.querySelector('.composer')
   const rect=el=>{const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,bottom:r.bottom}}
   return {viewport:innerWidth,docWidth:document.documentElement.scrollWidth,docHeight:document.documentElement.scrollHeight,
    stage:rect(stage),main:rect(main),scroll:rect(scroll),panel:rect(panel),composer:rect(composer),columns:getComputedStyle(stage).gridTemplateColumns}
  })
  assert.ok(layout.docWidth<=width+1,`horizontal page overflow at ${width}: ${layout.docWidth}`)
  assert.ok(layout.composer.bottom<=height+1,`composer fell below viewport at ${width}x${height}`)
  assert.ok(layout.main.width>220,`conversation is too narrow at ${width}`)
  if(width<=820)assert.ok(layout.scroll.height>100,`mobile history was squeezed below ${layout.scroll.height}px`)
  if(width>820)assert.ok(layout.panel.width>=260,`desktop feedback panel is too narrow at ${width}`)
  await page.screenshot({path:`${shots}/partner-chat-${width}x${height}.png`})
  console.log(`PASS ${width}x${height}: main ${Math.round(layout.main.width)}px, feedback ${Math.round(layout.panel.width)}px, composer visible`)
 }
 await viewport(page,390,844);await page.reload({waitUntil:'networkidle0'})
 await page.waitForSelector('#chat-message')
 assert.equal(await page.$('.question-feedback-panel'),null,'feedback should start closed on mobile')
 const history=await page.$eval('.conversation-scroll',el=>el.getBoundingClientRect().height)
 assert.ok(history>150,`mobile conversation should remain primary, got ${history}px`)
 await page.screenshot({path:`${shots}/partner-chat-mobile-default.png`})
 assert.deepEqual(errors,[],'no uncaught browser errors')
 console.log(`PASS synthetic feedback autosave: ${feedbackWrites} metadata write; zero inference endpoints configured`)
}finally{await browser.close()}
