import { session, BASE } from './e2e-lib.mjs'
const { browser, page } = await session()
const reqs=[]
page.on('response', r => { if (r.url().includes('/runs')) reqs.push(r.url()) })
await page.goto(BASE + '/agents?open=board-report-writer', { waitUntil: 'domcontentloaded' })
await page.waitForTimeout(6000)
console.log(reqs.join('\n'))
console.log(await page.locator('[aria-label="Recent runs"], .run-index').first().innerHTML())
await browser.close()
