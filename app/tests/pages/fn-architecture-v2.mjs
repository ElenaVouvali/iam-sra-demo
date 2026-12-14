export const pages = ['/chat']
export const flows = {
  'minimal interviewer completes a synthetic browser handoff': async (page, _errors, { go, expect, clickText }) => {
    await go(page, '/chat')
    await page.waitForSelector('[data-testid="chat-introduction"]')
    await clickText(page, 'button', 'Continue to the conversation')
    await page.waitForSelector('#chat-message')
    expect(!await page.$('[data-testid="chat-answer-options"]'), 'The architecture v2 interview should open with free text')
    async function send(text, expected) {
      await page.waitForFunction(() => document.querySelector('.composer button')?.disabled === true
                                  && document.querySelector('#chat-message')?.value === '')
      await page.$eval('#chat-message', (el, message) => {
        el.value = message
        el.dispatchEvent(new Event('input', { bubbles: true }))
      }, text)
      await page.click('.composer button')
      await page.waitForFunction((term) => [...document.querySelectorAll('.messages .respondent')]
                                  .some((node) => node.textContent.includes(term)), {}, text)
      await page.waitForFunction((term) => document.querySelector('.messages li:last-child')?.textContent.includes(term), {}, expected)
    }
    await send('I am a citizen.', 'city')
    await send('Coimbra', 'drone')
    if (process.env.SHOTS) {
      for (const width of [360,390,1440]) {
        try { await page.setViewport({width, height:900}) } catch(error) { if(!String(error).includes('setScreenOrientationOverride')) throw error }
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow at ${width}`)
        await page.screenshot({path:`${process.env.SHOTS}/conversation-${width}.png`,fullPage:true})
      }
    }

    await send('pause', 'pause')
    await go(page, '/chat')
    await page.waitForFunction(() => document.querySelector('.messages li:last-child')?.textContent.toLowerCase().includes('pause'))
    await send('continue', 'Welcome back')
    const answers = await page.$$eval('.messages .respondent', nodes => nodes.map(n => n.textContent))
    expect(answers.filter(x => x.includes('Coimbra')).length === 1, 'Refresh duplicated an earlier answer')
    async function sendAndWait(text, expected) {
      const current = await page.$$eval('.messages li', (nodes) => nodes.length)
      await page.waitForFunction(() => document.querySelector('#chat-message')?.value === '')
      await page.$eval('#chat-message', (el, message) => {
        el.value = message
        el.dispatchEvent(new Event('input', { bubbles: true }))
      }, text)
      await page.click('.composer button')
      try {
        await page.waitForFunction((previous) => document.querySelectorAll('.messages li').length > previous + 1, {}, current)
        if (expected) await page.waitForFunction((term) => document.querySelector('.messages li:last-child')?.textContent.includes(term), {}, expected)
      } catch (error) {
        throw new Error(`waiting after participant text ${JSON.stringify(text)} for ${JSON.stringify(expected)}: ${error.message}`)
      }
    }
    await sendAndWait('No.', 'without a pilot sitting inside it')
    await sendAndWait('What is a drone?', 'without a pilot sitting inside it')
    await sendAndWait('Noise worries me, and who would handle complaints?', 'do not have verified information')
    await sendAndWait('stop', 'Is there anything you would like to correct or add')
    expect(await page.$eval('.messages', el => !el.textContent.includes('Here is a copy of the points you shared')),
      'The end-of-interview handoff should not reproduce a long automatic summary')
    await sendAndWait('no changes', 'not a finding about your readiness')
    expect(await page.$eval('.messages', el => el.textContent.includes('This is not a finding about readiness')),
      'An unavailable mock assessment must not be presented as a readiness finding')
    await sendAndWait('no changes', 'recorded')
    await page.waitForSelector('.question-feedback-panel')
    const feedbackId=await page.$eval('#feedback-question-select',el=>el.value)
    expect(feedbackId,'A completed interviewer question should be available for partner feedback')
    await page.$eval(`#question-feedback-${feedbackId}`,el=>{el.value='The question is relevant.';el.dispatchEvent(new Event('input',{bubbles:true}))})
    await page.waitForFunction(()=>document.querySelector('.feedback-status')?.textContent.includes('Saved'),{timeout:10000})
    const downloaded = page.waitForResponse(response => response.url().includes('/export?format=jsonl'), { timeout: 10000 })
    await clickText(page, 'button', 'Save copy')
    const response = await downloaded
    expect(response.status() === 200, 'The browser download request failed')
    expect(response.headers()['content-type']?.includes('application/x-ndjson'),
      'The browser export should be served as JSONL')
    // This Firefox BiDi version cannot read network response bodies through
    // Puppeteer. Read the owner-authorised, idempotent export in the page.
    const exported = await page.evaluate(async (url) => (await fetch(url.replace('format=jsonl', 'format=json'))).json(), response.url())
    expect(exported.export_profile === 'participant_conversation' && !exported.indicator_assessments,
      'The browser export should contain participant information only')
    expect(exported.conversation.question_feedback[feedbackId]?.text==='The question is relevant.',
      'The saved question comment should be included against the original message ID')
    await clickText(page, 'button', 'Restart')
    await page.$eval('dialog[open] .row button:last-child', el => el.click())
    await page.waitForSelector('[data-testid="chat-introduction"]')
    expect(!await page.$('.messages .respondent'), 'Reset retained earlier answers')
    await clickText(page, 'button', 'Continue to the conversation')
    await page.focus('#chat-message')
    await page.keyboard.type('A line')
    await page.keyboard.down('Shift'); await page.keyboard.press('Enter'); await page.keyboard.up('Shift')
    expect(await page.$eval('#chat-message', el => el.value.includes('\n')), 'Shift+Enter should insert a newline')
    await clickText(page, 'button', 'End')
    await clickText(page, 'button', 'Withdraw and delete')
    await page.waitForFunction(() => !document.querySelector('#chat-message'))

  }
}
