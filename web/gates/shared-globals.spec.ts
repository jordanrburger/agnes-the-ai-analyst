import { test, expect } from '@playwright/test'
import type { PageEntry } from './lib/manifest'
import { gotoSettled } from './lib/render'

/** The pixel gate proves a page renders the SAME thing twice; it cannot tell a people table from
 *  an error message rendered just as deterministically. /admin/users started a fetch while the
 *  parser was still in the body and called `AgnesIdentity` from the response handler, and that
 *  helper used to be loaded `defer`, so on a fast local response the handler won and the page
 *  showed "Failed to load people: AgnesIdentity is not defined".
 *
 *  A gate server IS the fast response, which is what makes this worth asserting here rather than
 *  hoping production stays slow: restore the `defer` and the case below fails every run. The
 *  ordering itself is pinned at the source by tests/test_inline_scripts_do_not_race_deferred_globals.py;
 *  this says the page a user opens actually has its data in it. */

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
