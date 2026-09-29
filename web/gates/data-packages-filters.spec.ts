// web/gates/data-packages-filters.spec.ts
import { expect, test, type Page } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled, installClock, runSeed } from './lib/render'

const manifest = loadManifest()
const PATH = '/admin/data-packages'
const entry = manifest.pages.find((p) => p.path === PATH)!

interface Seen {
  count: string
  badge: string
  chip: string
  noResults: string
  headerCells: number
  /** `data-single-cat` of the open menu, '' when the menu is closed or full. */
  single: string
  /** Categories visible in the open menu; 0 when it is closed. */
  cats: number
}

// Everything is scoped to the first section: the packages list.
async function walk(page: Page, path: string): Promise<Seen[]> {
  await gotoSettled(page, path, entry)
  const pkg = page.locator('.adp-section').first()
  const seen: Seen[] = []
  const read = async () =>
    seen.push({
      count: (await pkg.locator('.fbar__count').textContent())?.trim() ?? '',
      badge: (await pkg.locator('.fbar-filter__n').isVisible())
        ? ((await pkg.locator('.fbar-filter__n').textContent())?.trim() ?? '')
        : '',
      chip: (await pkg.locator('.fbar-chip').count())
        ? ((await pkg.locator('.fbar-chip__edit').first().getAttribute('aria-label')) ?? '')
        : '',
      noResults: (await pkg.locator('.adp-noresults').isVisible())
        ? ((await pkg.locator('.adp-noresults').textContent())?.trim() ?? '')
        : '',
      headerCells: await pkg.locator('thead th').count(),
      single: (await pkg.locator('.fbar-menu').isVisible())
        ? ((await pkg.locator('.fbar-menu').getAttribute('data-single-cat')) ?? '')
        : '',
      cats: (await pkg.locator('.fbar-menu').isVisible())
        ? await pkg.locator('.fbar-cat:visible').count()
        : 0,
    })

  await pkg.getByRole('button', { name: /^Filter/ }).click()
  // A real pointer arriving at the category button fires `mouseenter` before the
  // click: the legacy toolbar's JS (unlike the React twin) opens a category on
  // hover as a preview, so a normal `.click()` here opens-then-immediately-closes
  // it on the Jinja side only. `dispatchEvent` fires the click without moving the
  // mouse there first, so both twins land in the same open state.
  await pkg.getByRole('button', { name: /^Sharing/ }).dispatchEvent('click')
  await page.getByRole('checkbox', { name: 'Shared', exact: true }).check()
  await pkg.getByRole('button', { name: 'Done' }).click()
  await read() // filtered: badge 1, one chip, "V of N packages"

  await pkg.locator('.fbar-chip__edit').first().click()
  await read() // chip edit: single-category menu, only Sharing visible
  await page.keyboard.press('Escape')

  await pkg.getByRole('button', { name: 'Clear Sharing filter' }).click()
  await read() // cleared: no badge, no chip, menu closed

  await pkg.getByRole('searchbox', { name: 'Search data packages' }).fill('zzz')
  await read() // nothing found: header kept, .adp-noresults shown
  return seen
}

test('/admin/data-packages filters behave as /_legacy/admin/data-packages', async ({ page }) => {
  await installClock(page, entry, manifest)
  const path = await runSeed(page, entry, manifest)
  const react = await walk(page, path)
  const legacy = await walk(page, `/_legacy${path}`)
  expect(react).toEqual(legacy)
  expect(react[0]!.badge).toBe('1')
  expect(react[0]!.chip).toBe('Edit filter — Sharing: Shared')
  expect(react[1]!.single).toBe('shared')
  expect(react[1]!.cats).toBe(1)
  expect(react[3]!.noResults).toBe('No packages match these filters.')
  expect(react[3]!.headerCells).toBeGreaterThan(0)
})
