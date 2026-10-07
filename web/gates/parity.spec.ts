/**
 * Pixel comparison, in two roles:
 *
 * - The **selftest** (render one page twice, compare exact) still blocks: two renders of one
 *   page must be byte-identical, or a live element needs a `masks` entry.
 * - The **legacy** comparison (a `spa:true` page against its `/_legacy` Jinja mirror) is
 *   advisory only, since the structural parity gate (`structure.spec.ts`) plus the a11y twin
 *   audit (`a11y.spec.ts`) are what blocks a flip now — a pixel diff is expected on a
 *   deliberate visual rewrite and was never the right signal to fail a build on. A diff over
 *   `maxDiffRatio` is recorded as a Playwright annotation and a line in
 *   `gates/output/pixel-report.md` for the reviewer to look at, not a failed assertion.
 */
import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { test, expect } from '@playwright/test'
import { PNG } from 'pngjs'
import { loadManifest, loadSpaRoutes, slugForPath, OUTPUT_DIR } from './lib/manifest'
import { renderOnce, runSeed, warmUp } from './lib/render'
import { comparePng } from './lib/compare'

const manifest = loadManifest()
const DIFFS = resolve(OUTPUT_DIR, 'diffs')
mkdirSync(DIFFS, { recursive: true })

export const PIXEL_REPORT = resolve(OUTPUT_DIR, 'pixel-report.md')
/** Every worker is its own process, so a per-process "header written" flag let each worker's first
 *  diff truncate the report and drop the lines other workers had already appended. The header is
 *  now claimed with an exclusive create (`wx`): exactly one process wins it, the rest only append.
 *  `instance.setup.ts` removes the previous run's report before any worker starts. */
function appendPixelReport(line: string): void {
  try {
    writeFileSync(
      PIXEL_REPORT,
      '# Pixel diff report (advisory)\n\n' +
        'No longer a blocking gate — see the structural parity gate (`structure.spec.ts`) and the ' +
        'a11y twin audit (`a11y.spec.ts`) for what blocks a flip. Each line below is one page whose ' +
        'React render differs from its Jinja mirror by more than `maxDiffRatio`: worth a look before ' +
        'the flip ships, not something to chase to zero.\n\n',
      { flag: 'wx' },
    )
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'EEXIST') throw err
  }
  writeFileSync(PIXEL_REPORT, `- ${line}\n`, { flag: 'a' })
}

function saveTriplet(slug: string, a: Buffer, b: Buffer, diff: Buffer): string {
  writeFileSync(resolve(DIFFS, `${slug}.a.png`), a)
  writeFileSync(resolve(DIFFS, `${slug}.b.png`), b)
  writeFileSync(resolve(DIFFS, `${slug}.diff.png`), diff)
  return resolve(DIFFS, `${slug}.diff.png`)
}

test.describe('parity: compare pipeline', () => {
  test('a deliberately altered render is reported as different', async ({ page }) => {
    const entry = manifest.pages.find((p) => !p.skip)
    test.skip(!entry, 'no un-skipped page in pages.json')
    const path = await runSeed(page, entry!, manifest)
    const a = await renderOnce(page, path, entry!, manifest)
    // z-index is load-bearing, not decoration: the marker sits at the viewport's
    // top-left corner, which on every page of the rail chrome is already covered
    // by the fixed nav rail. Without it the box paints UNDER the rail, the two
    // captures come back all but identical, and this test reports the comparer
    // as broken when it is the marker that was never visible.
    await page.addStyleTag({
      content:
        'body::after{content:"";position:fixed;inset:0 auto auto 0;width:200px;height:200px;background:#000;z-index:2147483647}',
    })
    const b = await page.screenshot({
      fullPage: true,
      animations: 'disabled',
      caret: 'hide',
      scale: 'css',
    })
    const result = comparePng(a, b)
    expect(result.diffRatio).toBeGreaterThan(0.005)
  })

  test('exact mode counts a one-pixel colour change that perceptual mode filters', () => {
    // A 4x4 opaque grey square; one pixel nudged by a delta below pixelmatch's 0.1 threshold.
    const make = (nudge: number): Buffer => {
      const png = new PNG({ width: 4, height: 4 })
      png.data.fill(128)
      for (let i = 3; i < png.data.length; i += 4) png.data[i] = 255
      png.data[0] = 128 + nudge
      return PNG.sync.write(png)
    }
    const a = make(0)
    const b = make(2)
    expect(comparePng(a, b, 'perceptual').diffRatio).toBe(0)
    expect(comparePng(a, b, 'exact').diffRatio).toBe(1 / 16)
    expect(comparePng(a, a, 'exact').diffRatio).toBe(0)
  })
})

/**
 * The selftest never reads `maxDiffRatio`: 0.001 of a 1280x800 capture is ~1,024
 * pixels, enough for a timestamp to slip through and make the legacy comparison
 * flaky later. Two renders of one page are identical or a live element is masked.
 * It also compares in `'exact'` mode — a zero limit on pixelmatch's perceptual count
 * would still let a one-pixel text-edge change through as ratio 0.
 */
const SELFTEST_MAX_DIFF_RATIO = 0

test.describe('parity: selftest (each page against itself)', () => {
  for (const entry of manifest.pages) {
    test(`${entry.path} renders deterministically`, async ({ page }) => {
      test.skip(Boolean(entry.skip ?? entry.skipParity), entry.skip ?? entry.skipParity)
      // Two full renders of one page plus one throwaway warm-up (see `warmUp`), and on the
      // tallest of them — the rendered API reference — a single `fullPage` screenshot is most
      // of the budget. On CI's two-worker runner two renders already overran the 60s global
      // timeout, failing as a timeout rather than a diff. `test.slow()` triples the budget for
      // the tests that render more than once; nothing about the comparison gets more tolerant.
      test.slow()
      const path = await runSeed(page, entry, manifest)
      await warmUp(page, path, entry, manifest)
      const first = await renderOnce(page, path, entry, manifest)
      const second = await renderOnce(page, path, entry, manifest)
      const result = comparePng(first, second, 'exact')
      const slug = `selftest-${slugForPath(entry.path)}`
      if (result.diffRatio > SELFTEST_MAX_DIFF_RATIO || result.sizeMismatch) {
        const where = saveTriplet(slug, first, second, result.diff)
        expect(
          result.sizeMismatch,
          `${entry.path}: page size differs between two renders — see ${where}`,
        ).toBe(false)
        expect(
          result.diffRatio,
          `${entry.path}: two renders differ (ratio ${result.diffRatio.toFixed(5)} > ${SELFTEST_MAX_DIFF_RATIO}) — see ${where}; add a 'masks' entry with a 'reason' for the live element; maxDiffRatio applies only to the legacy comparison`,
        ).toBeLessThanOrEqual(SELFTEST_MAX_DIFF_RATIO)
      }
    })
  }
})

test.describe('parity: legacy (React page against its Jinja mirror)', () => {
  const pairs = loadSpaRoutes().filter((r) => r.spa && r.legacy)
  test.skip(
    pairs.length === 0,
    'no spa:true route in web/spa-routes.json yet — nothing has been flipped to React',
  )
  for (const route of pairs) {
    const entry = manifest.pages.find((p) => p.path === route.path)
    test(`${route.path} pixel diff against /_legacy${route.path} (advisory)`, async ({
      page,
    }, testInfo) => {
      expect(
        entry,
        `${route.path} is spa:true but not in web/gates/pages.json — run scripts/list_web_routes.py --write`,
      ).toBeDefined()
      test.skip(Boolean(entry!.skip ?? entry!.skipParity), entry!.skip ?? entry!.skipParity)
      test.slow() // renders twice plus warm-up per path, same budget as the selftest above
      const path = await runSeed(page, entry!, manifest)
      await warmUp(page, path, entry!, manifest)
      await warmUp(page, `/_legacy${path}`, entry!, manifest)
      const react = await renderOnce(page, path, entry!, manifest)
      const legacy = await renderOnce(page, `/_legacy${path}`, entry!, manifest)
      const result = comparePng(react, legacy)
      const slug = `legacy-${slugForPath(route.path)}`
      const where = saveTriplet(slug, react, legacy, result.diff)
      const overBudget = result.sizeMismatch || result.diffRatio > entry!.maxDiffRatio
      if (!overBudget) return
      const description = result.sizeMismatch
        ? `${route.path}: React and Jinja pages differ in size — see ${where}`
        : `${route.path}: React render differs from the Jinja page (ratio ${result.diffRatio.toFixed(5)} > ${entry!.maxDiffRatio}) — see ${where}`
      testInfo.annotations.push({ type: 'pixel-diff', description })
      appendPixelReport(description)
    })
  }
})
