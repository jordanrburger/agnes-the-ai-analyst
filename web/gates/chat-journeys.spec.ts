import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import type { PageEntry } from './lib/manifest'
import { gotoSettled } from './lib/render'

/** Chat journey metrics — what reaches the wire (#2951).
 *
 *  chat.js times four journeys (`chat_load`, `chat_new`, `chat_open`, `chat_first_token`) and
 *  batches them to `POST /api/telemetry/web-journeys`. The durations themselves are a CI
 *  runner's noise and are not asserted; what IS deterministic, and what this gate holds, is
 *  the contract around them:
 *
 *    - an ended journey posts exactly one sample carrying only the contract's five keys —
 *      no content, ids or text can ride along;
 *    - a cancelled journey, a journey started while the flag is off, and a journey the tab
 *      was hidden during never reach the wire;
 *    - a 404/501 from the endpoint (switch off on an older server, DuckDB backend) stops the
 *      page from sending again.
 *
 *  The journeys are driven through the test hook rather than by clicking, so each case is one
 *  journey in isolation. The hook exists only when `window.__AGNES_STREAM_BENCH__` was set
 *  before chat.js evaluated — an init script here, nothing in production. The endpoint is
 *  intercepted, so the gate needs no server-side switch. */

const CONTRACT_KEYS = ['duration_ms', 'journey', 'layout_shift', 'long_task_ms', 'long_tasks']

/** How long "nothing was posted" is waited out. The flush is synchronous up to the `fetch`,
 *  so a request that was going to leave has left well inside this. */
const QUIET_MS = 300

interface JourneyHook {
  start: (name: string) => object | null
  end: (name: string, tag?: unknown) => void
  cancel: (name: string) => void
  tag: (name: string, tag: unknown) => void
  retag: (name: string, from: unknown, to: unknown) => void
  drop: (name: string, entry: object | null) => void
  pending: () => string[]
  flush: () => void
}

type Sample = Record<string, unknown>

function entry(path: string): PageEntry {
  return { path, maxDiffRatio: 0, masks: [] }
}

/** Open /chat with the hook exported and the endpoint intercepted; every body the page posts
 *  lands in the returned array. `status` is what the intercepted endpoint answers. */
async function openChat(
  page: Page,
  status = 204,
): Promise<{ posts: { samples: Sample[] }[]; errors: string[] }> {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  const posts: { samples: Sample[] }[] = []
  await page.route('**/api/telemetry/web-journeys', async (route) => {
    posts.push(route.request().postDataJSON() as { samples: Sample[] })
    await route.fulfill({ status })
  })
  await page.addInitScript(() => {
    ;(window as unknown as { __AGNES_STREAM_BENCH__: boolean }).__AGNES_STREAM_BENCH__ = true
  })
  await gotoSettled(page, '/chat', entry('/chat'))
  expect(errors, 'an uncaught error during the chat page bootstrap').toEqual([])
  // Whatever the page timed on its own before the test took over (the server may already
  // stamp the flag on) is not this test's; send it now and start from an empty record.
  await journeys(page, [['flush']])
  await page.waitForTimeout(QUIET_MS)
  posts.length = 0
  return { posts, errors }
}

/** One call on the hook: `['start', 'chat_open']`, `['flush']`, `['pending']`. Plain data, so
 *  it crosses into the page without evaluating any source string there. */
type Op = ['start' | 'end' | 'cancel', string] | ['flush'] | ['pending']

/** Run `ops` in order against the hook inside the page; returns what the last `pending` saw
 *  (or `[]`). `flag` sets the <body> attribute the `/chat` route stamps from the switch — it is
 *  read at call time, so it can change mid-page. */
async function journeys(page: Page, ops: Op[], flag: '0' | '1' = '1'): Promise<string[]> {
  return page.evaluate(
    ({ ops, flag }) => {
      const hook = (window as unknown as { __agnesStreamBench?: { journeys?: JourneyHook } })
        .__agnesStreamBench?.journeys
      if (!hook) throw new Error('chat.js did not export __agnesStreamBench.journeys')
      document.body.dataset.webJourneyMetrics = flag
      let pending: string[] = []
      for (const [op, name] of ops) {
        if (op === 'pending') pending = hook.pending()
        else if (op === 'flush') hook.flush()
        else hook[op](name as string)
      }
      return pending
    },
    { ops, flag },
  )
}

/** Make the tab report hidden (and back) the way a real tab switch does. */
async function setHidden(page: Page, hidden: boolean): Promise<void> {
  await page.evaluate((hidden) => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => (hidden ? 'hidden' : 'visible'),
    })
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)
}

test.describe('chat journey metrics: only finished, visible journeys reach the wire', () => {
  test('an ended journey posts one sample with only the contract keys', async ({ page }) => {
    const { posts, errors } = await openChat(page)
    await journeys(page, [['start', 'chat_open']])
    await page.waitForTimeout(20)
    await journeys(page, [['end', 'chat_open'], ['flush']])
    await expect.poll(() => posts.length).toBe(1)

    const samples = posts[0]?.samples ?? []
    expect(samples).toHaveLength(1)
    const sample: Sample = samples[0] ?? {}
    expect(Object.keys(sample).sort()).toEqual(CONTRACT_KEYS)
    expect(sample.journey).toBe('chat_open')
    expect(typeof sample.duration_ms).toBe('number')
    expect(sample.duration_ms as number).toBeGreaterThanOrEqual(0)
    expect(sample.duration_ms as number).toBeLessThanOrEqual(600_000)
    expect(Number.isInteger(sample.long_tasks)).toBe(true)
    expect(sample.long_tasks as number).toBeGreaterThanOrEqual(0)
    expect(sample.long_task_ms as number).toBeGreaterThanOrEqual(0)
    expect(sample.layout_shift as number).toBeGreaterThanOrEqual(0)
    expect(sample.layout_shift as number).toBeLessThanOrEqual(100)
    expect(await journeys(page, [['pending']])).toEqual([])
    expect(errors).toEqual([])
  })

  test('a cancelled journey posts nothing', async ({ page }) => {
    const { posts, errors } = await openChat(page)
    // Ending after a cancel must not resurrect it.
    await journeys(page, [
      ['start', 'chat_open'],
      ['cancel', 'chat_open'],
      ['end', 'chat_open'],
      ['flush'],
    ])
    await page.waitForTimeout(QUIET_MS)
    expect(posts).toEqual([])
    expect(await journeys(page, [['pending']])).toEqual([])
    expect(errors).toEqual([])
  })

  test('with the flag off nothing is timed or posted', async ({ page }) => {
    const { posts, errors } = await openChat(page)
    const pending = await journeys(
      page,
      [['start', 'chat_open'], ['pending'], ['end', 'chat_open'], ['flush']],
      '0',
    )
    expect(pending, 'a journey started while the flag is "0"').toEqual([])
    await page.waitForTimeout(QUIET_MS)
    expect(posts).toEqual([])
    expect(errors).toEqual([])
  })

  test('a journey the tab was hidden during is dropped', async ({ page }) => {
    const { posts, errors } = await openChat(page)
    await journeys(page, [['start', 'chat_open']])
    await setHidden(page, true)
    await setHidden(page, false)
    await journeys(page, [['end', 'chat_open'], ['flush']])
    await page.waitForTimeout(QUIET_MS)
    expect(posts, 'a journey that spanned a hidden tab was reported').toEqual([])
    expect(errors).toEqual([])
  })

  test("a late failure drops only its own journey, not a newer gesture's", async ({ page }) => {
    const { errors } = await openChat(page)
    const pending = await page.evaluate(() => {
      const hook = (window as unknown as { __agnesStreamBench: { journeys: JourneyHook } })
        .__agnesStreamBench.journeys
      document.body.dataset.webJourneyMetrics = '1'
      const first = hook.start('chat_new')
      hook.start('chat_new') // a second New chat before the first create failed
      hook.drop('chat_new', first)
      return hook.pending()
    })
    expect(pending).toEqual(['chat_new'])
    expect(errors).toEqual([])
  })

  test('a retag moves a pending journey onto the reconnected socket', async ({ page }) => {
    const { posts, errors } = await openChat(page)
    await page.evaluate(() => {
      const hook = (window as unknown as { __agnesStreamBench: { journeys: JourneyHook } })
        .__agnesStreamBench.journeys
      document.body.dataset.webJourneyMetrics = '1'
      const oldSock = {}
      const newSock = {}
      hook.start('chat_open')
      hook.tag('chat_open', oldSock)
      hook.retag('chat_open', oldSock, newSock)
      hook.end('chat_open', oldSock) // the dropped socket no longer owns it
      if (!hook.pending().includes('chat_open')) throw new Error('old socket ended it')
      hook.end('chat_open', newSock)
      hook.flush()
    })
    await expect.poll(() => posts.length).toBe(1)
    expect(errors).toEqual([])
  })

  test('a 404 from the endpoint stops the page sending', async ({ page }) => {
    const { posts, errors } = await openChat(page, 404)
    for (let i = 0; i < 2; i += 1) {
      await journeys(page, [['start', 'chat_open'], ['end', 'chat_open'], ['flush']])
      await page.waitForTimeout(QUIET_MS)
    }
    expect(posts, 'the page kept posting after a 404').toHaveLength(1)
    expect(errors).toEqual([])
  })
})
