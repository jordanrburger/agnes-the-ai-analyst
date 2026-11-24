import { chromium } from '@playwright/test'

const [, , base, token, path, out, message] = process.argv
const browser = await chromium.launch()
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
await context.addCookies([{ name: 'access_token', value: token, url: base }])
const page = await context.newPage()
await page.goto(`${base}${path}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)
const settle = async () => {
  let last = ''
  let stable = 0
  for (let i = 0; i < 120 && stable < 4; i += 1) {
    await page.waitForTimeout(2000)
    const now = await page.locator('main').innerText().catch(() => '')
    stable = now === last ? stable + 1 : 0
    last = now
  }
}
if (message) {
  const box = page.locator('textarea').first()
  await box.click()
  await box.fill(message)
  await box.press('Enter')
  await page.waitForTimeout(4000)
  await settle()
}
await page.screenshot({ path: out, fullPage: false })
console.log(page.url())
console.log((await page.locator('main').innerText().catch(() => '')).slice(-1500))
await browser.close()
