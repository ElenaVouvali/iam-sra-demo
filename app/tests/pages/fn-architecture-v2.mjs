export const pages = ['/chat']
export const flows = {
  'architecture v2 free text, pause and authorised refresh': async (page, _errors, { go, expect, clickText }) => {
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
  }
}
