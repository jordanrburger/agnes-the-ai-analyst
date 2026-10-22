import { expect, test } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled } from './lib/render'

const manifest = loadManifest()
const PATH = '/admin/data-sources'
const entry = manifest.pages.find((p) => p.path === PATH)!

test('Upload a file in the CSV pane opens the Library upload window', async ({ page }) => {
  await gotoSettled(page, PATH, entry)
  await page
    .getByRole('button', { name: '+ Add source' })
    .or(page.getByRole('link', { name: 'Add source', exact: true }))
    .first()
    .click()
  await page.getByText('CSV / files', { exact: true }).click()
  await page
    .getByRole('link', { name: 'Upload a file', exact: true })
    .or(page.getByRole('button', { name: 'Upload a file', exact: true }))
    .click()
  await page.waitForURL((url) => url.pathname === '/library')
  const dialog = page.getByRole('dialog', { name: 'Upload files' })
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect.poll(() => new URL(page.url()).searchParams.has('upload')).toBe(false)
})
