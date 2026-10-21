import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import type { Manifest, PageEntry } from './lib/manifest'
import { PNG } from 'pngjs'
import { capture, gotoSettled, renderOnce, warmUp } from './lib/render'
import { comparePng } from './lib/compare'
import { sameRuleCounts } from './lib/allowlist'

/** The gates' own guards, proved on synthetic pages instead of on the app.
 *
 *  Every gate here answers the same question — is the thing being measured the thing the gate
 *  claims to be measuring — and each guard was added because the answer had quietly been "no".
 *  The pages are served by `page.route`, so nothing in this file needs the gate server: the
 *  guards are about navigation and bookkeeping, not about any particular route's markup. */

const PROBE = '/_gate-probe'
const ELSEWHERE = '/_gate-elsewhere'
const MANIFEST: Manifest = { viewport: { width: 1280, height: 800 }, globalMasks: [], pages: [] }

function probeEntry(over: Partial<PageEntry> = {}): PageEntry {
  return { path: PROBE, maxDiffRatio: 0, masks: [], ...over }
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

/** `capture` grows the viewport to the document's height for a page taller than it (lib/render.ts),
 *  and the page reacts to a bigger viewport: it was the difference between a `<pre>` block's edge
 *  landing one row taller or shorter on /setup-advanced. These prove the two halves of that — the
 *  reaction is waited for, the viewport comes back — on synthetic pages, so a `capture` that reverts
 *  to a plain `fullPage` screenshot, or stops waiting after the resize, fails here instead of once in
 *  twenty CI runs. */
test.describe('gates: the capture is of the page as the reader would see it', () => {
  // A 1x1 transparent PNG.
  const PIXEL = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
    'base64',
  )

  test('a lazy image the resize brings into view is loaded before the photograph', async ({
    page,
  }) => {
    let served = 0
    await page.route('**/_gate-lazy.png', async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 400))
      served++
      await route.fulfill({ status: 200, contentType: 'image/png', body: PIXEL })
    })
    // Far enough below the fold that no lazy-load threshold reaches it at the configured viewport.
    await stub(
      page,
      '<!doctype html><title>probe</title><div style="height:9000px">tall</div>' +
        '<img loading="lazy" width="40" height="40" src="/_gate-lazy.png">',
    )
    await gotoSettled(page, PROBE, probeEntry())
    expect(served, 'the image is below the fold, so nothing has asked for it yet').toBe(0)

    await capture(page)
    expect(
      served,
      'the capture returned before the image its own resize brought into view had arrived — ' +
        'the photograph would show it as missing in one render and present in the next',
    ).toBe(1)
  })

  test('the viewport is put back and the whole document is photographed', async ({ page }) => {
    await stub(page, '<!doctype html><title>probe</title><div style="height:3000px">tall</div>')
    await gotoSettled(page, PROBE, probeEntry())
    const before = page.viewportSize()

    const png = PNG.sync.read(await capture(page))

    expect(page.viewportSize(), 'the next render must start from the configured viewport').toEqual(
      before,
    )
    expect(png.height, 'the capture is shorter than the document').toBeGreaterThanOrEqual(3000)
  })
})

/** A fresh browser context's first fetch of a resource is not always the same bytes, decoded the same
 *  way, as every fetch after it — measured on /home's lazy screenshot: render 1 (network-fresh) and
 *  render 2 (served from the browser's own cache) differed at a rounded corner in the same 84 pixels
 *  every time, while render 2 and a render 3 agreed exactly. `warmUp` exists to absorb that first,
 *  different fetch before either of the renders a comparison actually looks at. Proved here with a
 *  route that hands back a different image on its first hit than on every later one — nothing about
 *  the real bug depends on which layer of Chromium disagreed with itself, only that the first fetch
 *  and the rest do. */
test.describe("gates: a resource's first fetch does not leak into a render that is meant to be compared", () => {
  // Two solid-colour 2x2 PNGs, one pixel apart, so a `page.route` counter can make the first
  // response differ from every later one the way the browser's own cache did on /home.
  const png = (grey: number): Buffer => {
    const p = new PNG({ width: 2, height: 2 })
    p.data.fill(grey)
    for (let i = 3; i < p.data.length; i += 4) p.data[i] = 255
    return PNG.sync.write(p)
  }
  const FIRST_FETCH = png(0)
  const LATER_FETCH = png(255)

  test('warmUp absorbs the first fetch so two later renders compare equal', async ({ page }) => {
    let served = 0
    await page.route('**/_gate-cached.png', async (route) => {
      served++
      await route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: served === 1 ? FIRST_FETCH : LATER_FETCH,
      })
    })
    await stub(
      page,
      '<!doctype html><title>probe</title><img width="2" height="2" src="/_gate-cached.png">',
    )

    await warmUp(page, PROBE, probeEntry(), MANIFEST)
    const first = await renderOnce(page, PROBE, probeEntry(), MANIFEST)
    const second = await renderOnce(page, PROBE, probeEntry(), MANIFEST)

    expect(served, "warmUp's render must be the one that takes the first, different fetch").toBe(3)
    expect(
      comparePng(first, second, 'exact').diffRatio,
      'the two renders being compared must both be past the first fetch, or the comparison is ' +
        'about which one got there first, not about the page',
    ).toBe(0)
  })

  test('without warmUp, the same page fails exactly the way /home did', async ({ page }) => {
    let served = 0
    await page.route('**/_gate-cached.png', async (route) => {
      served++
      await route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: served === 1 ? FIRST_FETCH : LATER_FETCH,
      })
    })
    await stub(
      page,
      '<!doctype html><title>probe</title><img width="2" height="2" src="/_gate-cached.png">',
    )

    const first = await renderOnce(page, PROBE, probeEntry(), MANIFEST)
    const second = await renderOnce(page, PROBE, probeEntry(), MANIFEST)

    expect(
      comparePng(first, second, 'exact').diffRatio,
      'this must fail without warmUp — it is the control for the test above',
    ).toBeGreaterThan(0)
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
