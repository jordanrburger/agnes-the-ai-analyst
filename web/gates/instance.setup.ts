import { test as setup } from '@playwright/test'
import { seed as seedDataPackage } from './seed/data-package'

/**
 * Instance state every gate sees, created before any spec runs.
 *
 * A seed that creates an entity changes more than its own page: the data-package seed's package,
 * shared with Everyone, is a row on `/admin/data-packages` and a card on the Library's
 * `/data-packages`. Left to its entry, whether those pages carry it depended on which of them the
 * runner scheduled before `/admin/data-packages/{package_id}` — the a11y baseline was recorded with
 * the card and a run that reached `/data-packages` first failed on the empty state's link instead.
 * Running the seed here pins the state for every page in every worker; the entry's own `seed`
 * then finds the row by slug and returns its path, so the detail page is unchanged.
 *
 * A seed that only ever affects its own page does not belong here.
 */
setup('seed instance-wide state', async ({ page }) => {
  await seedDataPackage(page)
})
