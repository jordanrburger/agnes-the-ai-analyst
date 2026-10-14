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
  single: string
  cats: number
}

async function walk(page: Page, path: string): Promise<Seen[]> {
  await gotoSettled(page, path, entry)
  const toolbar = page.locator('.index-toolbar')
  const pkg = page.locator('.adp-section').first()
  const seen: Seen[] = []
  const read = async () =>
    seen.push({
      count: (await pkg.locator('.fbar-group__n').textContent())?.trim() ?? '',
      badge: (await toolbar.locator('.fbar-filter__n').isVisible())
        ? ((await toolbar.locator('.fbar-filter__n').textContent())?.trim() ?? '')
        : '',
      chip: (await page.locator('.fbar-chip').count())
        ? ((await page.locator('.fbar-chip__edit').first().getAttribute('aria-label')) ?? '')
        : '',
      noResults: (await pkg.locator('.state-panel__text').isVisible())
        ? ((await pkg.locator('.state-panel__text').textContent())?.trim() ?? '')
        : '',
      headerCells: await pkg.locator('thead th').count(),
      single: (await page.locator('.fbar-menu').isVisible())
        ? ((await page.locator('.fbar-menu').getAttribute('data-single-cat')) ?? '')
        : '',
      cats: (await page.locator('.fbar-menu').isVisible())
        ? await page.locator('.fbar-cat:visible').count()
        : 0,
    })

  await expect(page.locator('.index-toolbar')).toHaveCount(1)
  await expect(page.locator('.adp-section .fbar')).toHaveCount(0)

  await toolbar.getByRole('button', { name: /^Filter/ }).click()
  await page.getByRole('button', { name: /^Sharing/ }).dispatchEvent('click')
  await page.getByRole('checkbox', { name: 'Shared', exact: true }).check()
  await page.getByRole('button', { name: 'Done' }).click()
  await read()

  await page.locator('.fbar-chip__edit').first().click()
  await read()
  await page.keyboard.press('Escape')

  await page.getByRole('button', { name: 'Clear Sharing filter' }).click()
  await read()

  await toolbar
    .getByRole('searchbox', { name: 'Search data packages and memory domains' })
    .fill('zzz')
  await read()
  return seen
}

test('/admin/data-packages shared toolbar walks through its states', async ({ page }) => {
  await installClock(page, entry, manifest)
  const path = await runSeed(page, entry, manifest)
  const react = await walk(page, path)
  expect(react[0]!.badge).toBe('1')
  expect(react[0]!.chip).toBe('Edit filter — Sharing: Shared')
  expect(react[0]!.count).toMatch(/^\d+ of \d+ data packages?$/)
  expect(react[1]!.single).toBe('shared')
  expect(react[1]!.cats).toBe(1)
  expect(react[2]!.chip).toBe('')
  expect(react[3]!.noResults).toBe('No data packages match your search or filters.')
  expect(react[3]!.headerCells).toBeGreaterThan(0)
})
