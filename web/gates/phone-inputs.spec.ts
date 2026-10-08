import { test, expect } from '@playwright/test'
import { loadManifest, loadSpaRoutes } from './lib/manifest'
import { gotoSettled, installClock, installReturningReader, runSeed } from './lib/render'

const manifest = loadManifest()
const spaRoutes = loadSpaRoutes().filter((r) => r.spa)
const PHONE = { width: 375, height: 812 }

test.describe('phone: React page text fields are 16px so iOS does not zoom', () => {
  test.use({ viewport: PHONE })
  for (const route of spaRoutes) {
    const entry = manifest.pages.find((p) => p.path === route.path)
    test(route.path, async ({ page }) => {
      test.skip(!entry, `${route.path} is not in web/gates/pages.json — the parity gate reports it`)
      test.skip(Boolean(entry!.skip), entry!.skip)
      const path = await runSeed(page, entry!, manifest)
      await installClock(page, entry!, manifest)
      await installReturningReader(page)
      await gotoSettled(page, path, entry!)
      const small = await page.evaluate(() =>
        [
          ...document.querySelectorAll<HTMLElement>(
            'input:not([type=checkbox], [type=radio], [type=range], [type=color], [type=file], [type=button], [type=submit], [type=reset], [type=image], [type=hidden]), textarea, select',
          ),
        ]
          .filter((e) => e.checkVisibility())
          .map((e) => ({
            field: e.id || e.getAttribute('name') || e.getAttribute('aria-label') || e.tagName,
            size: getComputedStyle(e).fontSize,
          }))
          .filter((f) => parseFloat(f.size) < 16),
      )
      expect(small, `${route.path}: a text field under 16px makes iOS zoom on focus`).toEqual([])
    })
  }
})
