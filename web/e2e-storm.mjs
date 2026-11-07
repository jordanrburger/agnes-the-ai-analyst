import { session, BASE, OUT } from './e2e-lib.mjs'
const tag = process.argv[2]
const { browser, page } = await session()
let n = 0
await page.route(/\/api\/chat\/sessions\/[^/]+\/files(\?.*)?$/, (route) => {
  n += 1
  route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'sandbox paused' }) })
})
await page.goto(BASE + '/agents?open=board-report-writer', { waitUntil: 'domcontentloaded' })
await page.waitForTimeout(10000)
console.log(tag, 'files requests in 10s:', n)
await page.screenshot({ path: OUT + 'storm-' + tag + '.png' })
await browser.close()
