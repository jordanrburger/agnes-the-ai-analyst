import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import type { PageEntry } from './lib/manifest'
import { gotoSettled } from './lib/render'
import { sameRuleCounts } from './lib/allowlist'

/** The gates' own guards, proved on synthetic pages instead of on the app.
 *
 *  Every gate here answers the same question — is the thing being measured the thing the gate
 *  claims to be measuring — and each guard was added because the answer had quietly been "no".
 *  The pages are served by `page.route`, so nothing in this file needs the gate server: the
 *  guards are about navigation and bookkeeping, not about any particular route's markup. */

const PROBE = '/_gate-probe'
const ELSEWHERE = '/_gate-elsewhere'

function probeEntry(over: Partial<PageEntry> = {}): PageEntry {
  return { path: PROBE, ...over }
}

/** Serve both synthetic documents from the browser itself, ahead of the network. */
async function stub(page: Page, probeBody: string): Promise<void> {
  const html = (body: string) => ({ status: 200, contentType: 'text/html', body })
  await page.route(`**${PROBE}`, (route) => route.fulfill(html(probeBody)))
  await page.route(`**${ELSEWHERE}`, (route) =>
    route.fulfill(html('<!doctype html><title>elsewhere</title><p>elsewhere</p>')),
  )
}

test.describe('gates: a page must still be itself when it is measured', () => {
  test('a client-side redirect fired while the page settles fails the gate', async ({ page }) => {
    // 200 ms is comfortably after `settle` finishes waiting on fonts and well before its 1000 ms
    // timer ends, so the redirect lands squarely in the window the first landing check cannot see.
    await stub(
      page,
      '<!doctype html><title>probe</title><p>probe</p>' +
        `<script>setTimeout(() => location.replace(${JSON.stringify(ELSEWHERE)}), 200)</script>`,
    )

    let message = ''
    try {
      await gotoSettled(page, PROBE, probeEntry({ settleMs: 1000 }))
    } catch (error) {
      message = (error as Error).message
    }

    await page.waitForURL(`**${ELSEWHERE}`)
    expect(new URL(page.url()).pathname, 'the synthetic page did not actually redirect').toBe(
      ELSEWHERE,
    )
    expect(
      message,
      'a page that redirects during the settle would be screenshotted and axe-audited as the route ' +
        'that was requested — the gate must refuse it, not measure the destination',
    ).toContain(ELSEWHERE)
  })

  test('a React route whose bundle never mounted fails the gate', async ({ page }) => {
    // The shell exactly as the server sends it, with no bundle behind it: 200, the right path,
    // and neither notice element — the state a manifest entry pointing at a missing script
    // leaves behind. Two identical screenshots and zero axe findings, and both gates green.
    await stub(
      page,
      '<!doctype html><title>probe</title><div id="agnes-spa"><div data-page-skeleton></div></div>',
    )

    let message = ''
    try {
      await gotoSettled(page, PROBE, probeEntry({ settleMs: 50 }))
    } catch (error) {
      message = (error as Error).message
    }

    expect(
      message,
      'an empty SPA shell renders no page at all, and nothing else about it looks wrong — the ' +
        'gate must refuse it rather than adopt a blank screenshot as the baseline',
    ).toContain('#agnes-spa')
  })

  test('a React route whose bundle mounted is accepted', async ({ page }) => {
    await stub(
      page,
      '<!doctype html><title>probe</title><div id="agnes-spa"></div>' +
        "<script>document.getElementById('agnes-spa').append(document.createElement('main'))</script>",
    )
    await gotoSettled(page, PROBE, probeEntry({ settleMs: 50 }))
    expect(new URL(page.url()).pathname).toBe(PROBE)
  })

  test('a page that stays on its path through the settle is accepted', async ({ page }) => {
    await stub(page, '<!doctype html><title>probe</title><p>probe</p>')
    await gotoSettled(page, PROBE, probeEntry({ settleMs: 50 }))
    expect(new URL(page.url()).pathname).toBe(PROBE)
  })
})

test('gates: a re-keyed a11y baseline is told apart from a real regression', () => {
  // What a flip to React does to the allowlist: the same findings, every one under a new selector.
  const jinja = [{ id: 'color-contrast' }, { id: 'color-contrast' }, { id: 'link-name' }]
  expect(
    sameRuleCounts(jinja, [
      { id: 'link-name' },
      { id: 'color-contrast' },
      { id: 'color-contrast' },
    ]),
    'same rules, same counts — only the selectors moved',
  ).toBe(true)
  expect(
    sameRuleCounts(jinja, [...jinja, { id: 'color-contrast' }]),
    'one more color-contrast is a regression, whatever the selectors say',
  ).toBe(false)
  expect(
    sameRuleCounts(jinja, [{ id: 'color-contrast' }, { id: 'color-contrast' }]),
    'a rule that stopped firing is a real change too, and must not be waved through as a re-key',
  ).toBe(false)
})

test('TEMP retry probe: fails once, passes on the CI retry', async ({}, testInfo) => {
  expect(testInfo.retry).toBeGreaterThan(0)
})
