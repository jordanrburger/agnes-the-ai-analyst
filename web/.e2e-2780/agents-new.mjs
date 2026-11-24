import { chromium } from '@playwright/test'
const [, , base, token, out, mode] = process.argv
const browser = await chromium.launch()
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
await context.addCookies([{ name: 'access_token', value: token, url: base }])
const page = await context.newPage()
await page.goto(`${base}/agents`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2000)
await page.getByRole('button', { name: /new agent/i }).first().click()
await page.waitForTimeout(1500)
if (mode === 'blank') {
  await page.getByText('Start blank', { exact: true }).click()
} else {
  await page.getByText(mode, { exact: true }).click()
  await page.waitForTimeout(1500)
  await page.screenshot({ path: out.replace('.png', '-template.png') })
  const labels = await page.locator('dialog button, [role=dialog] button').evaluateAll((els) => els.map((e) => e.textContent?.trim()))
  console.log('dialog buttons:', JSON.stringify(labels))
  await page.getByText('Use template', { exact: true }).click()
}
await page.waitForTimeout(8000)
await page.screenshot({ path: out })
console.log(page.url())
await browser.close()
