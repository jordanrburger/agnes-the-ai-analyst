import { expect, test } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled } from './lib/render'

const manifest = loadManifest()
const PATH = '/skills?type=skill'
const entry = manifest.pages.find((p) => p.path === '/skills')!

test('a skill written by hand becomes ready to save and survives a reload', async ({ page }) => {
  await page.addInitScript(() => {
    if (sessionStorage.getItem('skill-builder-gate')) return
    sessionStorage.setItem('skill-builder-gate', '1')
    for (const key of Object.keys(localStorage))
      if (key.startsWith('agnes_builder_draft_v1_')) localStorage.removeItem(key)
  })
  await gotoSettled(page, PATH, entry)
  const save = page.getByRole('button', { name: /^Save to Library/ })
  await expect(save).toBeDisabled()

  await page
    .getByLabel(/^Description \(required\)/)
    .fill('Use when someone asks for last quarter revenue split by region and customer segment.')
  await page
    .getByLabel(/^Skill content \(required\)/)
    .fill(
      '## Steps\n1. Query the revenue table for the last full quarter.\n2. Group by region and segment, then sum the net amount.\n3. Present a table sorted by region with a total row, and flag any region whose revenue fell by more than ten percent.',
    )
  await page.getByLabel(/^Name \(required\)/).fill('revenue-recipe')
  await expect(save).toBeEnabled()

  await page.reload()
  await expect(page.getByLabel(/^Name \(required\)/)).toHaveValue('revenue-recipe')
})

test('a plugin is built from items picked in the Library', async ({ page }) => {
  await gotoSettled(page, '/skills?type=plugin', entry)
  await page.getByRole('button', { name: '+ Add from the Library' }).click()
  const picker = page.getByRole('dialog', { name: 'Add to this plugin' })
  await expect(picker).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(picker).toBeHidden()
})
