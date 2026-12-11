export const pages = ['/chat', '/legacy']
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
async function waitUntil(fn, message) {
  const end = Date.now() + 15000
  while (Date.now() < end) { if (await fn()) return; await wait(80) }
  throw new Error(message)
}

export const flows = {
  'chat introduction, profile suggestions and free text': async (page, _errors, { go, expect, clickText }) => {
    await go(page, '/chat')
    await waitUntil(() => page.$('[data-testid="chat-introduction"]'), 'Chat introduction did not open')
    expect(!await page.$('[data-testid="chat-answer-options"]'), 'Profile question appeared before introduction')
    await clickText(page, 'button', 'Continue to the conversation')
    await waitUntil(() => page.$('[data-testid="chat-answer-options"]'), 'Perspective choices did not appear')
    const optionText = await page.$eval('[data-testid="chat-answer-options"]', el => el.textContent)
    expect(optionText.includes('Citizen') && optionText.includes('Organisation or institution') && optionText.includes('Technology expert or researcher'), 'Profile suggestions missing')
    const freeText = await page.$('#chat-message')
    expect(freeText && await page.$eval('#chat-message', el => !el.disabled), 'Free-text input is unavailable beside profile suggestions')
    await page.$eval('#chat-message', el => { el.value = 'I am a citizen.'; el.dispatchEvent(new Event('input', { bubbles: true })) })
    expect(await page.$eval('#chat-message', el => el.value === 'I am a citizen.'), 'Natural-language profile answer could not be entered')
  },
  'retired legacy bookmark opens the current chat': async (page, _errors, { go, expect }) => {
    await go(page, '/legacy')
    await waitUntil(() => page.url().endsWith('/chat'), 'Legacy bookmark did not redirect to chat')
    expect(await page.$('[data-testid="chat-introduction"]'), 'Redirect did not open the conversational tool')
  },
  'catalogue, detail, keyboard and Back': async (page, _errors, { go, back, expect, clickText }) => {
    await go(page, '/')
    await page.keyboard.press('Tab')
    const focus = await page.evaluate(() => ({ text: document.activeElement.textContent, outline: getComputedStyle(document.activeElement).outlineStyle }))
    expect(focus.text.includes('Skip to content') && focus.outline !== 'none', 'Skip link needs visible keyboard focus')
    await page.$eval('input[type=search]', el => { el.value = 'IAM-SRA2'; el.dispatchEvent(new Event('input', { bubbles: true })) })
    await clickText(page, 'a', 'Open tool')
    await page.waitForSelector('h1')
    expect((await page.title()).includes('IAM-SRA2 · IAM-SRA'), 'Detail branding')
    await back(page)
    await page.waitForSelector('input[type=search]')
    expect(await page.$eval('input[type=search]', el => el.value === 'IAM-SRA2'), 'Catalogue search was not restored')
  }
}
