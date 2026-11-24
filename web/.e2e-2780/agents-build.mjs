import { chromium } from '@playwright/test'
const [, , base, token, out, job] = process.argv
const browser = await chromium.launch()
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
await context.addCookies([{ name: 'access_token', value: token, url: base }])
const page = await context.newPage()
const posts = []
page.on('request', (r) => { if (r.method() !== 'GET' && r.url().includes('/api/')) posts.push(`${r.method()} ${new URL(r.url()).pathname} ${(r.postData() || '').slice(0, 160)}`) })
await page.goto(`${base}/agents`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2000)
await page.getByRole('button', { name: /new agent/i }).first().click()
await page.waitForTimeout(1500)
await page.locator('[role=dialog] textarea').first().fill(job)
await page.getByText('Build it', { exact: true }).click()
for (let i = 0; i < 40; i += 1) { await page.waitForTimeout(3000); if (!page.url().includes('/agents?') || i > 30) break }
await page.waitForTimeout(15000)
await page.screenshot({ path: out })
console.log(page.url())
console.log(posts.join('\n'))
await browser.close()
