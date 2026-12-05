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

  test('a cover painted as a background image at the top edge is content, not padding', async ({
    page,
  }) => {
    await page.setContent(
      `<div id="agnes-spa"><div style="border:1px solid #ccc;width:300px"><div style="height:150px;background:linear-gradient(#eee,#ccc)"></div><p style="margin:0;padding:0 16px">Gates app</p></div></div>`,
    )
    expect(await findLayoutDefects(page)).toEqual([])
  })

  test('heading-typography: a subtitle whose margin class an inline margin overrides is reported', async ({
    page,
  }) => {
    await page.setContent(
      `<style>.mt-2{margin-top:8px}</style><div id="agnes-spa"><div style="width:420px"><h1 style="font-size:28px;line-height:1.2;margin:0">Sign in to Agnes</h1><p class="mt-2" style="font-size:15px;line-height:1.5;margin:0">Use your work account.</p></div></div>`,
    )
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['heading-gap'])
  })

  test('heading-typography: a search field or an image glued under a heading is reported', async ({
    page,
  }) => {
    await page.setContent(
      `<div id="agnes-spa"><div style="width:420px"><h2 style="font-size:16px;line-height:1.3;margin:0">Configure your AI tool</h2><input placeholder="Search tools" style="margin:2px 0 0;border:1px solid #ccc;width:300px"><h2 style="font-size:16px;line-height:1.3;margin:24px 0 0">Preview</h2><img alt="" width="200" height="80" style="display:block;margin:0;background:#ddd" src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></div></div>`,
    )
    const defects = await findLayoutDefects(page)
    expect(defects.map((d) => d.kind)).toEqual(['heading-gap', 'heading-gap'])
  })

  test('heading-typography: a heading set apart from its text, with actions beside it, is clean', async ({
    page,
  }) => {
    await page.setContent(
      `<div id="agnes-spa"><div style="width:600px;position:relative"><div style="display:flex;justify-content:space-between;align-items:center"><h1 style="font-size:28px;line-height:1.2;margin:0">Sign in to Agnes</h1><button style="margin:0">Help</button></div><p style="font-size:15px;line-height:1.5;margin:12px 0 0">Use your work account.</p><h2 style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);margin:0">Options</h2><p style="margin:0">Pick one.</p></div></div>`,
    )
    expect(await findLayoutDefects(page)).toEqual([])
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

test('layout: a very long Documentation query does not widen the page', async ({ page }) => {
  const term = 'x'.repeat(200)
  await installReturningReader(page)
  await page.goto('/documentation')
  const search = page.getByRole('search').getByRole('searchbox')
  await search.fill('x'.repeat(10_000))
  await search.press('Enter')

  const assertSearchFits = async () => {
    await expect(page).toHaveURL((url) => url.searchParams.get('q') === term)
    await page.getByRole('heading', { name: new RegExp(term) }).waitFor()
    await page.locator('[data-state-kind="nothing_found"]').waitFor()
    await page.evaluate(() => document.fonts.ready)
    const overflow = await page.evaluate(() => {
      const root = document.documentElement
      return root.scrollWidth - root.clientWidth
    })
    expect(overflow, 'horizontal document overflow in pixels').toBe(0)
  }

  await assertSearchFits()
  await page.reload()
  await assertSearchFits()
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
