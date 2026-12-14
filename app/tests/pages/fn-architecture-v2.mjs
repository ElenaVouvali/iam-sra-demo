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
    await sendAndWait('stop', 'Here is a copy of the points you shared')
    await sendAndWait('no changes', 'assessment could not be completed')
    expect(await page.$eval('.messages', el => el.textContent.includes('This is not a finding about readiness')),
      'An unavailable mock assessment must not be presented as a readiness finding')
    await sendAndWait('no changes', 'recorded')
    await page.waitForSelector('#reviewer-feedback')
    const downloaded = page.waitForResponse(response => response.url().includes('/export?format=json'), { timeout: 10000 })
    await page.$eval('details:has(button)', () => {
      for (const section of document.querySelectorAll('details')) {
        if (section.querySelector('summary')?.textContent === 'Download a copy') section.open = true
      }
    })
    await clickText(page, 'button', 'Download JSON')
    const response = await downloaded
    expect(response.status() === 200, 'The browser download request failed')
    // This Firefox BiDi version cannot read network response bodies through
    // Puppeteer. Read the owner-authorised, idempotent export in the page.
    const exported = await page.evaluate(async (url) => (await fetch(url)).json(), response.url())
    expect(exported.export_profile === 'participant_conversation' && !exported.indicator_assessments,
      'The browser export should contain participant information only')
  }
}
