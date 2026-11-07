import { session, BASE, OUT } from './e2e-lib.mjs'
const { browser, page } = await session()
await page.goto(BASE + '/agents?open=board-report-writer', { waitUntil: 'domcontentloaded' })
await page.waitForTimeout(7000)
await page.screenshot({ path: OUT + (process.argv[2] || 'wait') + '.png' })
await browser.close()
