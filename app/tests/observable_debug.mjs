import puppeteer from 'puppeteer-core'
import { mkdirSync,writeFileSync,readdirSync,chmodSync } from 'node:fs'
const base=process.env.BASE, out=process.env.IAM_TEST_OUTPUT
mkdirSync(out,{recursive:true,mode:0o700})
const browser=await puppeteer.launch({browser:'firefox',executablePath:process.env.FIREFOX || '/usr/bin/firefox',headless:true})
const page=await browser.newPage();const errors=[];let phase='boot';page.on('pageerror',err=>errors.push({phase,message:String(err.message || err).replace(process.env.IAM_TEST_DEV_TOKEN,'[removed]').replace(process.env.IAM_TEST_ACCESS_TOKEN,'[removed]').slice(0,200),stack:String(err.stack||'').slice(0,800)}))
async function viewport(p,width,height){
 const context=p.mainFrame().browsingContext
 if(context?.setViewport)await context.setViewport({viewport:{width,height},devicePixelRatio:1})
 else await p.setViewport({width,height})
 await p.waitForFunction(w=>Math.abs(innerWidth-w)<3,{},width)
}
async function button(p,text){const found=await p.$$('button');for(const b of found){if((await b.evaluate(el=>el.textContent)).includes(text)){await b.click();return}}throw Error('button_missing')}
async function send(text){
 await page.waitForFunction(()=>{const b=document.querySelector('form.composer button');return b && !document.querySelector('[aria-live="polite"]')?.textContent?.includes('Preparing') && !b.disabled || document.querySelector('#chat-message')})
 const count=await page.$$eval('.messages li',els=>els.length)
 await page.$eval('#chat-message',(el,t)=>{el.value=t;el.dispatchEvent(new Event('input',{bubbles:true}))},text)
 await page.focus('#chat-message');await page.keyboard.press('Enter')
 await page.waitForFunction(n=>document.querySelectorAll('.messages li').length>n && !Array.from(document.querySelectorAll('[role="status"]')).some(el=>el.textContent.includes('Preparing your response') || el.textContent.includes('Message sent')),{},count)
}
try{
 await viewport(page,1280,1000)
 await page.goto(base+'/chat',{waitUntil:'networkidle0'})
 await page.waitForSelector('#interview-access')
 await page.type('#interview-access',process.env.IAM_TEST_ACCESS_TOKEN)
 await button(page,'Open interview');await page.waitForSelector('[data-testid="chat-introduction"]')
 await button(page,'Continue to the conversation')
 phase='interview'; await send('I am a citizen.');await send('Madrid');await send('No.');await send('Please explain what a drone is.')
 await page.waitForFunction(()=>document.querySelector('.messages')?.textContent.includes('without a pilot sitting inside'))
 await send('What do you mean?')
 const before=await page.$$eval('.messages .respondent',els=>els.length)
 phase='refresh'; await page.reload({waitUntil:'networkidle0'});await page.waitForSelector('#chat-message')
 if(await page.$$eval('.messages .respondent',els=>els.length)!==before)throw Error('refresh_duplicate')
 await send('pause');await send('Continue')
 await page.screenshot({path:out+'/participant-desktop.png',fullPage:true})
 phase='inspector'; const inspector=await browser.newPage();await inspector.goto(base+'/dev/chat',{waitUntil:'networkidle0'})
 await inspector.waitForSelector('#dev-access');await inspector.type('#dev-access',process.env.IAM_TEST_DEV_TOKEN)
 await button(inspector,'Unlock inspector');await inspector.waitForSelector('#trace-turn')
 await button(inspector,'Refresh trace')
 await inspector.waitForFunction(()=>document.querySelector('#trace-turn')?.options.length>0)
 await inspector.select('#trace-turn',await inspector.$eval('#trace-turn',el=>Array.from(el.options).at(-3)?.value || el.options[0].value))
 await inspector.waitForFunction(()=>document.querySelector('aside')?.textContent.includes('Flag this turn'))
 await inspector.$$eval('aside textarea',els=>{els[0].value='Check this explanation.';els[0].dispatchEvent(new Event('input',{bubbles:true}));els[1].value='A clear answer with its source.';els[1].dispatchEvent(new Event('input',{bubbles:true}))})
 await button(inspector,'Save separate developer note')
 await button(inspector,'Replay validation offline')
 await inspector.waitForFunction(()=>document.querySelector('aside')?.textContent.includes('network_calls'))
 const exported=await inspector.evaluate(async token=>{
  const caps=await (await fetch('/api/sra-assessment/v1/capabilities')).json()
  const sid=caps.sessions.at(-1).id
  const res=await fetch(`/api/sra-assessment/v1/dev/sessions/${sid}/trace`,{headers:{Authorization:'Bearer '+token}})
  const trace=(await res.json()).trace
  const md=await (await fetch(`/api/sra-assessment/v1/dev/sessions/${sid}/trace?format=markdown`,{headers:{Authorization:'Bearer '+token}})).text()
  return {trace,md}
 },process.env.IAM_TEST_DEV_TOKEN)
 const serialized=JSON.stringify(exported)
 if(serialized.includes(process.env.IAM_TEST_DEV_TOKEN) || serialized.includes(process.env.IAM_TEST_ACCESS_TOKEN))throw Error('secret_in_trace')
 const natural=exported.trace.turns.find(t=>t.events.some(e=>e.stage==='prompt.build'))
 if(!natural || !natural.events.some(e=>e.stage==='prompt.build' && e.content_status==='screened'))throw Error('prompt_not_captured')
 writeFileSync(out+'/trace.json',JSON.stringify(exported.trace,null,2),{mode:0o600})
 writeFileSync(out+'/trace.md',exported.md,{mode:0o600})
 await inspector.screenshot({path:out+'/inspector-desktop.png',fullPage:true})
 phase='mobile';for(const p of [page,inspector])await viewport(p,390,844)
 for(const p of [page,inspector])if(await p.evaluate(()=>innerWidth)>420)throw Error('mobile_viewport_not_applied')
 await page.screenshot({path:out+'/participant-mobile.png',fullPage:true});await inspector.screenshot({path:out+'/inspector-mobile.png',fullPage:true})
 for(const p of [page,inspector])if(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('horizontal_overflow')
 for(const filename of readdirSync(out))chmodSync(out+'/'+filename,0o600)
 if(errors.length){console.log('Browser error types:',JSON.stringify(errors));throw Error('browser_runtime_error')}
 console.log('PASS: access bootstrap, free text/Enter, explanation, clarification, pause/resume, refresh, authenticated inspector, flag, offline replay, safe exports, desktop/mobile.')
}finally{await browser.close()}
