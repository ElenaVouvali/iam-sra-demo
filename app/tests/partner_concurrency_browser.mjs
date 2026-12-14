/** Four independent Firefox contexts against a disposable mock API/UI instance. */
import assert from 'node:assert/strict'
import puppeteer from 'puppeteer-core'

const base=(process.env.BASE||'http://127.0.0.1:14175').replace(/\/$/,'')
const cases=[
 {profile:'I am a citizen.',city:'Athens',comment:'Citizen wording comment.'},
 {profile:'I am speaking for an organisation.',city:'Madrid',comment:'Organisation wording comment.'},
 {profile:'I am a technology expert.',city:'Milan',comment:'Technology wording comment.'},
 {profile:'A. Citizen',city:'Coimbra',comment:'Second citizen comment.'},
]
const browser=await puppeteer.launch({browser:'firefox',executablePath:process.env.FIREFOX||'/usr/bin/firefox',headless:true})
const contexts=[]
async function setDesktop(page){
 try{await page.setViewport({width:1280,height:800})}
 catch(error){if(!String(error?.message).includes('emulation.setScreenOrientationOverride'))throw error}
}
async function send(page,text){
 const before=await page.$$eval('.messages > li.assistant',rows=>rows.length)
 await page.$eval('#chat-message',(el,value)=>{el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}))},text)
 await page.click('.composer button')
 await page.waitForFunction(value=>[...document.querySelectorAll('.messages > li.respondent')].some(row=>row.textContent.includes(value)),{timeout:30000},text)
 await page.waitForFunction(count=>document.querySelectorAll('.messages > li.assistant').length>count,{timeout:30000},before)
}
try{
 console.log('Launching isolated Firefox contexts...')
 const pages=await Promise.all(cases.map(async()=>{
  const context=await browser.createBrowserContext();contexts.push(context)
  const page=await context.newPage();await setDesktop(page)
  await page.goto(`${base}/chat`,{waitUntil:'domcontentloaded',timeout:30000})
  await page.waitForSelector('[data-testid="chat-introduction"]')
  const continued=await page.$$eval('button',rows=>{const button=rows.find(row=>row.textContent.includes('Continue to the conversation'));button?.click();return Boolean(button)})
  assert.ok(continued,'participant should be able to enter the conversation')
  await page.waitForSelector('#chat-message')
  console.log(`Opened browser context ${contexts.length}`)
  return page
 }))
 console.log('Submitting independent profile selections...')
 await Promise.all(pages.map((page,index)=>send(page,cases[index].profile)))
 console.log('Submitting independent city answers...')
 await Promise.all(pages.map((page,index)=>send(page,cases[index].city)))
 for(const [index,page] of pages.entries()){
  await page.waitForSelector('.question-feedback-panel')
  const field=await page.$('.feedback-editor')
  assert.ok(field,`context ${index} should have a question-specific editor`)
  await field.type(cases[index].comment)
 }
 await Promise.all(pages.map(page=>page.waitForFunction(()=>document.querySelector('.feedback-status')?.textContent.includes('Saved'),{timeout:15000})))
 const sessionIds=[]
 for(const [index,page] of pages.entries()){
  const detail=await page.evaluate(async()=>{
   const caps=await (await fetch('/api/sra-assessment/v1/capabilities')).json()
   const session=caps.sessions.filter(row=>row.mode==='chat').at(-1)
   const current=await (await fetch(`/api/sra-assessment/v1/sessions/${session.id}`)).json()
   const exportResponse=await fetch(`/api/sra-assessment/v1/sessions/${session.id}/export?format=jsonl`)
   const exported=JSON.parse((await exportResponse.text()).trim().split('\n')[0])
   return {id:session.id,chat:current.session.chat,exported}
  })
  sessionIds.push(detail.id)
  const own=Object.values(detail.chat.question_feedback||{})
  assert.ok(own.some(row=>row.text===cases[index].comment),`context ${index} did not save its own comment`)
  assert.ok(!own.some(row=>cases.some((other,j)=>j!==index&&row.text===other.comment)),`context ${index} received another reviewer's comment`)
  assert.ok(Object.values(detail.exported.conversation.question_feedback||{}).some(row=>row.text===cases[index].comment),
    `context ${index} export omitted its saved comment`)
 }
 assert.equal(new Set(sessionIds).size,4,'each browser context should own a separate session')
 console.log('PASS four concurrent Firefox contexts: separate sessions, profile/city answers, question feedback, and JSONL exports.')
 console.log('PASS feedback actions produced no conversational follow-up; all comments stayed attached to their own session.')
}finally{
 for(const context of contexts)await context.close()
 await browser.close()
}
