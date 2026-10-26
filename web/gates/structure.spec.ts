import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { test, expect } from '@playwright/test'
import { loadManifest, loadSpaRoutes, slugForPath, OUTPUT_DIR } from './lib/manifest'
import { gotoSettled, installClock, installReturningReader, runSeed } from './lib/render'
import { contentRootFor, diffStructure, extractStructure } from './lib/structure'

const manifest = loadManifest()
const STRUCTURE_DIR = resolve(OUTPUT_DIR, 'structure')
mkdirSync(STRUCTURE_DIR, { recursive: true })

test.describe('structure: extraction', () => {
  test('a field is named by its label alone, wrapped or linked by `for`', async ({ page }) => {
    await page.setContent(`
      <div id="wrapped"><label>Kind <select><option>All</option><option>Local</option></select></label></div>
      <div id="linked"><label for="k">Kind</label><select id="k"><option>All</option><option>Local</option></select></div>
    `)
    const wrapped = await extractStructure(page, '#wrapped', [])
    const linked = await extractStructure(page, '#linked', [])
    expect(wrapped.actions).toEqual([{ role: 'field', name: 'Kind', kind: 'select' }])
    expect(linked.actions).toEqual(wrapped.actions)
  })

  test('an aria-hidden subtree is neither a record nor an action', async ({ page }) => {
    await page.setContent(`
      <div id="root">
        <p>Tokens</p>
        <select id="flt-status" class="sr-only" tabindex="-1" aria-hidden="true">
          <option>Active</option><option>Revoked</option>
        </select>
        <span aria-hidden="true"><button>Hidden</button></span>
        <button>Revoke</button>
      </div>
    `)
    const structure = await extractStructure(page, '#root', [])
    expect(structure.records).toEqual(['Tokens', 'Revoke'])
    expect(structure.actions).toEqual([{ role: 'button', name: 'Revoke' }])
    expect(
      await page.locator('#flt-status').evaluate((el) => (el as HTMLElement).style.display),
    ).toBe('')
  })

  test('an aria-hidden glyph inside a link or button is not part of its name', async ({ page }) => {
    await page.setContent(`
      <div id="root">
        <a href="/admin/tokens/t1"><span aria-hidden="true">↗</span> Open</a>
        <span id="lbl"><span aria-hidden="true">✕</span>Close panel</span>
        <button aria-labelledby="lbl"><span aria-hidden="true">✕</span></button>
        <label><span aria-hidden="true">★</span>Search <input type="search" /></label>
      </div>
    `)
    const { actions } = await extractStructure(page, '#root', [])
    expect(actions).toEqual([
      { role: 'link', name: 'Open', href: '/admin/tokens/t1' },
      { role: 'button', name: 'Close panel' },
      { role: 'field', name: 'Search', kind: 'search' },
    ])
  })
})

test.describe('structure: React page matches its Jinja mirror', () => {
  const pairs = loadSpaRoutes().filter((r) => r.spa && r.legacy)
  // `test.skip(condition, reason)` only takes effect against a test IT RUNS INSIDE — with
  // zero `spa:true` routes the `for` below registers no test() at all, and a spec file with
  // no registered tests is not merely "all skipped": `playwright test structure` (this file
  // in isolation, the way `gates:structure` invokes it) reports "No tests found" and exits
  // non-zero. One always-present, explicitly-skipped placeholder keeps that invocation green
  // until the first route flips.
  if (pairs.length === 0) {
    test('no spa:true route in web/pages yet', () => {
      test.skip(
        true,
        'nothing has been flipped to React — see web/gates/parity.spec.ts for the same guard',
      )
    })
  }
  for (const route of pairs) {
    const entry = manifest.pages.find((p) => p.path === route.path)
    test(`${route.path} has the same records and actions as /_legacy${route.path}`, async ({
      page,
    }) => {
      expect(
        entry,
        `${route.path} is spa:true but has no gate record in web/pages — run scripts/list_web_routes.py --write`,
      ).toBeDefined()
      test.skip(Boolean(entry!.skip), entry!.skip)

      // Clock only — no pixel masks. The masked regions are dropped from the extracted structure
      // instead (extractStructure's own `masks` argument), so `visibility:hidden` never has to
      // touch this page: nothing here is a screenshot.
      await installClock(page, entry!, manifest)
      await installReturningReader(page)

      const path = await runSeed(page, entry!, manifest)
      const masks = [...manifest.globalMasks, ...entry!.masks]
      const contentRoot = contentRootFor(route.chrome)

      await gotoSettled(page, path, entry!)
      const react = await extractStructure(page, contentRoot, masks)

      await gotoSettled(page, `/_legacy${path}`, entry!)
      const legacyRoot = (await page.locator(contentRoot).count())
        ? contentRoot
        : contentRootFor('app')
      const legacy = await extractStructure(page, legacyRoot, masks)

      const slug = slugForPath(route.path)
      writeFileSync(
        resolve(STRUCTURE_DIR, `${slug}.json`),
        JSON.stringify({ react, legacy }, null, 2),
      )

      const findings = diffStructure(react, legacy)
      expect(findings, findings.join('\n')).toEqual([])
    })
  }
})
