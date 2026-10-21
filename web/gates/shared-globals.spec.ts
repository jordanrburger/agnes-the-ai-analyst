import { test, expect } from '@playwright/test'
import type { PageEntry } from './lib/manifest'
import { gotoSettled } from './lib/render'

/** The pixel gate proves a page renders the SAME thing twice; it cannot tell a people table from
 *  an error message rendered just as deterministically. These two pages rendered neither, on a
 *  timer: their inline scripts start a fetch while the parser is still in the body and call
 *  `AgnesIdentity` / `AgnesTime` from the response handler, and those helpers used to be loaded
 *  `defer` — so on a fast local response the handler won and /admin/users showed "Failed to load
 *  people: AgnesIdentity is not defined" while /admin/adoption showed nothing at all (a
 *  `.catch(() => {})` ate the same ReferenceError).
 *
 *  A gate server IS the fast response, which is what makes this worth asserting here rather than
 *  hoping production stays slow: restore the `defer` and the /admin/users case below fails every
 *  run. The /admin/adoption case did NOT reproduce against this server — its fetch lands later —
 *  which is exactly why it is asserted rather than assumed. The ordering itself is pinned at the
 *  source by tests/test_inline_scripts_do_not_race_deferred_globals.py; this says the page a user
 *  opens actually has its data in it. */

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

  test('/admin/adoption lists people', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))

    await gotoSettled(page, '/_legacy/admin/adoption', entry('/_legacy/admin/adoption'))

    expect(errors, 'an uncaught error during the page bootstrap').toEqual([])
    await expect(page.locator('#users-body')).not.toContainText('Loading…')
  })
})
