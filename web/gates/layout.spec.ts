import { test, expect } from '@playwright/test'
import { loadManifest, loadSpaRoutes } from './lib/manifest'
import { gotoSettled, installClock, installReturningReader, runSeed } from './lib/render'
import { findLayoutDefects } from './lib/layout'

const manifest = loadManifest()
const spaRoutes = loadSpaRoutes().filter((r) => r.spa)

const card = (body: string) =>
  `<section style="border:1px solid #ccc;border-radius:12px;width:600px;padding:20px 24px">${body}</section>`

test.describe('layout: detection', () => {
  test('a link left to the browser default colour is reported', async ({ page }) => {
    await page.setContent(`<div id="agnes-spa"><p><a href="/x">Open</a></p></div>`)
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['ua-link'])
  })

  test('a bordered table inside a bordered card is reported', async ({ page }) => {
    await page.setContent(
      `<div id="agnes-spa">${card(
        `<h3>Tables</h3><table style="border:1px solid #ccc;width:100%"><tr><td>a</td></tr><tr><td>b</td></tr><tr><td>c</td></tr></table>`,
      )}</div>`,
    )
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['nested-frame'])
  })

  test('padding stacked from two layers is reported', async ({ page }) => {
    await page.setContent(
      `<div id="agnes-spa"><div style="border:1px dashed #ccc;padding:28px 22px;width:600px"><div style="padding:32px 16px"><p style="margin:0">Nothing here yet.</p></div></div></div>`,
    )
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['stacked-padding'])
  })

  test('a bordered list of plain text inside a bordered card is reported', async ({ page }) => {
    await page.setContent(
      `<div id="agnes-spa">${card(
        `<div style="border:1px solid #ccc;padding:8px"><ul style="margin:0;padding-left:16px"><li>one</li><li>two</li><li>three</li></ul></div>`,
      )}</div>`,
    )
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['nested-frame'])
  })

  test('a later edge-aligned row does not mask padding before the first text', async ({ page }) => {
    await page.setContent(
      `<div id="agnes-spa"><div style="border:1px solid #ccc;width:600px"><p style="margin:0;padding:56px 64px">Nothing here yet.</p><p style="margin:0">footer</p></div></div>`,
    )
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['stacked-padding'])
  })

  test('a card with one layer of padding, a styled link and a borderless table is clean', async ({
    page,
  }) => {
    await page.setContent(
      `<div id="agnes-spa">${card(
        `<h3>Tables</h3><p>See <a href="/x" style="color:#1a56db">details</a>.</p><table style="width:100%"><tr><td>a</td></tr></table>`,
      )}</div>`,
    )
    expect(await findLayoutDefects(page)).toEqual([])
  })
})

test.describe('layout: React pages have no stacked frames, padding or unstyled links', () => {
  if (spaRoutes.length === 0) {
    test('no spa:true route in web/pages yet', () => {
      test.skip(true, 'nothing has been flipped to React')
    })
  }
  for (const route of spaRoutes) {
    const entry = manifest.pages.find((p) => p.path === route.path)
    test(route.path, async ({ page }) => {
      test.skip(
        !entry,
        `${route.path} has no gate record in web/pages — the parity gate reports it`,
      )
      test.skip(Boolean(entry!.skip), entry!.skip)
      const path = await runSeed(page, entry!, manifest)
      await installClock(page, entry!, manifest)
      await installReturningReader(page)
      await gotoSettled(page, path, entry!)
      const defects = await findLayoutDefects(page)
      expect(
        defects.map((d) => `${d.kind} @ ${d.target}: ${d.detail}`),
        `${route.path}: fix the shared pattern in web/src/patterns/, not the page — see docs/frontend-spa.md → Spacing and frames`,
      ).toEqual([])
    })
  }
})
