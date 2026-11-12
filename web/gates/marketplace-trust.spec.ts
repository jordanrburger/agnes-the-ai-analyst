// web/gates/marketplace-trust.spec.ts
import { expect, test, type Page } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled, installClock, runSeed } from './lib/render'
import { seed as seedFleaItem } from './seed/marketplace-flea'

const manifest = loadManifest()
const PATH = '/marketplace'
const entry = manifest.pages.find((p) => p.path === PATH)!

interface CatalogRow {
  key: string
  page: { type_key: string; trust_level: string; marketplace_label: string; ownership: string }
}

const VERIFIED_LEVELS = new Set(['org', 'verified'])

async function catalogRows(page: Page): Promise<CatalogRow[]> {
  const response = await page.request.get('/api/library/page?destination=marketplace')
  expect(response.ok()).toBe(true)
  const body = (await response.json()) as { sections: { rows: CatalogRow[] }[] }
  return body.sections
    .flatMap((section) => section.rows)
    .filter((row) => ['skill', 'plugin'].includes(row.page.type_key))
    .filter((row) => row.page.ownership !== 'admin_visible')
}

const keysOf = (rows: CatalogRow[]) => [...new Set(rows.map((row) => row.key))].sort()

async function shownKeys(page: Page): Promise<string[]> {
  await expect(page.locator('[data-card-title]').first()).toBeVisible()
  const hrefs = await page
    .locator('[data-card-title]')
    .evaluateAll((links) => links.map((link) => link.getAttribute('href') ?? ''))
  return [
    ...new Set(
      hrefs
        .map((href) => new URL(href, 'http://gate.invalid').searchParams.get('sel') ?? '')
        .filter(Boolean),
    ),
  ].sort()
}

async function pickFilter(page: Page, category: string, value: string): Promise<void> {
  await page
    .getByRole('button', { name: /^Filter/ })
    .first()
    .click()
  await page.getByRole('button', { name: new RegExp(`^${category}`) }).dispatchEvent('click')
  await page.getByRole('checkbox', { name: value, exact: true }).check()
  await page.getByRole('button', { name: 'Done' }).click()
}

test('/marketplace filters by Trust and by the Flea Market', async ({ page }) => {
  await installClock(page, entry, manifest)
  await runSeed(page, entry, manifest)
  await seedFleaItem(page)
  const rows = await catalogRows(page)
  const verified = rows.filter((row) => VERIFIED_LEVELS.has(row.page.trust_level))
  const community = rows.filter((row) => !VERIFIED_LEVELS.has(row.page.trust_level))
  expect(verified.length).toBeGreaterThan(0)
  expect(community.length).toBeGreaterThan(0)

  await gotoSettled(page, PATH, entry)
  await pickFilter(page, 'Trust', 'Community')
  await expect(page).toHaveURL(/trust=Community/)
  expect(await shownKeys(page)).toEqual(keysOf(community))

  await gotoSettled(page, `${PATH}?tab=verified`, entry)
  expect(await shownKeys(page)).toEqual(keysOf(verified))

  const fleaSkills = rows.filter(
    (row) => row.page.type_key === 'skill' && row.page.marketplace_label === 'Flea Market',
  )
  expect(fleaSkills.length).toBeGreaterThan(0)
  await gotoSettled(page, `${PATH}?view=skills`, entry)
  await pickFilter(page, 'Marketplace', 'Flea Market')
  await expect(page).toHaveURL(/mkt=Flea\+Market|mkt=Flea%20Market/)
  expect(await shownKeys(page)).toEqual(keysOf(fleaSkills))
})
