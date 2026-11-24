import { chromium } from '@playwright/test'
const [, , base, token, path, out] = process.argv
const browser = await chromium.launch()
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
await context.addCookies([{ name: 'access_token', value: token, url: base }])
const page = await context.newPage()
await page.goto(`${base}${path}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(3000)
await page.evaluate(() => document.querySelectorAll('*').forEach((el) => { if (el.scrollHeight > el.clientHeight + 50) el.scrollTop = 0 }))
await page.waitForTimeout(1000)
await page.screenshot({ path: out })
console.log('choice buttons:', await page.getByRole('button', { name: /S · Skip/ }).count())
await browser.close()
