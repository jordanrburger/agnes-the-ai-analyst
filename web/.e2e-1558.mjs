import { chromium } from '@playwright/test'
const base = 'http://127.0.0.1:9250'
const out = process.argv[2]
const prompts = process.argv.slice(3)
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
for (const [i, prompt] of prompts.entries()) {
  await page.goto(`${base}/chat`)
  const box = page.getByRole('textbox').first()
  await box.waitFor({ timeout: 30000 })
  await box.fill(prompt)
  await box.press('Enter')
  const card = page.getByText(/needs your OK/).first()
  await card.waitFor({ timeout: 60000 })
  await page.waitForTimeout(800)
  const el = page.locator('[data-slot="tool-call-approval"], [class*="approval"]').filter({ hasText: 'needs your OK' }).last()
  const target = (await el.count()) ? el : page
  await target.screenshot({ path: `${out}/${i}-${prompt}.png` })
  const details = page.getByRole('button', { name: /Details/ }).last()
  if (await details.count()) {
    await details.click()
    await page.waitForTimeout(400)
    await target.screenshot({ path: `${out}/${i}-${prompt}-details.png` })
  }
  await page.screenshot({ path: `${out}/${i}-${prompt}-page.png`, fullPage: false })
}
await browser.close()
