/** Public Configurable route smoke check. No credentials or API requests are sent. */
import assert from 'node:assert/strict'
import puppeteer from 'puppeteer-core'

const base=(process.env.BASE||'http://127.0.0.1:14173').replace(/\/$/,'')
const browser=await puppeteer.launch({browser:'firefox',executablePath:process.env.FIREFOX||'/usr/bin/firefox',headless:true})
try{
 const page=await browser.newPage()
 const apiRequests=[]
 page.on('request',request=>{if(new URL(request.url()).pathname.startsWith('/api/'))apiRequests.push(request.url())})
 for(const path of ['/','/chat','/methodology']){
  await page.goto(base+path,{waitUntil:'networkidle0'})
  await page.waitForFunction(()=>location.pathname==='/configurable')
  assert.equal(await page.$eval('h1',element=>element.textContent.trim()),'Configurable SRAA')
  assert.ok(await page.$('input[type="password"]'),'The application access gate should remain visible')
 }
 await page.goto(base+'/dev/chat',{waitUntil:'networkidle0'})
 assert.equal(await page.$('input[type="password"]'),null)
 assert.ok(!(await page.$eval('body',element=>element.textContent)).includes('Developer inspector'),
  'The public build must not mount the developer inspector')
 assert.deepEqual(apiRequests,[],'Route navigation must not create sessions or call APIs')
 console.log('PASS public Configurable route redirects, authentication gate and hidden developer route; zero API requests.')
}finally{await browser.close()}
