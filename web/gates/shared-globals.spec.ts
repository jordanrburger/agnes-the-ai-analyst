import { test, expect } from '@playwright/test'
import type { PageEntry } from './lib/manifest'
import { gotoSettled } from './lib/render'

function entry(path: string): PageEntry {
  return { path, maxDiffRatio: 0, masks: [] }
}

test.describe('shared globals: the page renders its data, not a race', () => {
  test('/admin/users lists people', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))

    await gotoSettled(page, '/_legacy/admin/users', entry('/_legacy/admin/users'))

    expect(errors, 'an uncaught error during the page bootstrap').toEqual([])
    await expect(page.locator('#users-loading')).toBeHidden()
    expect(
      await page.locator('#users-tbody tr').count(),
      'the people table is empty — the gate server seeds accounts, so this is the bootstrap failing',
    ).toBeGreaterThan(0)
  })
})
