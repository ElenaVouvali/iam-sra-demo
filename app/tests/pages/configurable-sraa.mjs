export const pages = ['/configurable', '/methodology']

export const flows = {
  'Configurable SRAA route, branding and authenticated alias': async (page, _errors, { go, expect }) => {
    await go(page, '/configurable')
    await page.waitForSelector('h1')
    expect(await page.$eval('h1', el => el.textContent.trim()) === 'Configurable SRAA', 'Canonical route branding is missing')
    expect(await page.title() === 'Configurable SRAA | IAM-CC', 'Browser title is incorrect')
    expect(await page.$('input[type="password"]'), 'Application access code form is missing')
    expect(!await page.$('[data-testid="developer-inspector"]'), 'Developer diagnostics must stay unavailable')
    await go(page, '/methodology')
    expect(await page.$eval('h1', el => el.textContent.trim()) === 'Configurable SRAA', 'Backward-compatible route did not reach the protected Studio')
  },
}
