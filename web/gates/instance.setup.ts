import { rmSync } from 'node:fs'
import { resolve } from 'node:path'
import { test as setup } from '@playwright/test'
import { OUTPUT_DIR } from './lib/manifest'
import { ensureAgent } from './seed/agent-builder'
import { ensureArtifact } from './seed/artifact'
import { seed as seedDataPackage } from './seed/data-package'
import { ensureConnection } from './seed/mcp-connection'
import { seed as seedRecipe } from './seed/recipe'
import { ensureSemanticModel } from './seed/semantic-object'
import { ensureSessionTranscript } from './seed/session-transcript'
import { seed as seedStoreSubmission } from './seed/store-submission'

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
  await ensureConnection(page)
  await seedRecipe(page)
  await ensureSemanticModel(page)
  await seedStoreSubmission(page)
  await ensureSessionTranscript(page)
  await ensureAgent(page)
  await ensureArtifact(page)
})

// The advisory pixel report is appended to by every worker (parity.spec.ts), so it is cleared here,
// once, before any of them starts — never by a worker, which would erase another worker's lines.
setup("clear the previous run's pixel report", () => {
  rmSync(resolve(OUTPUT_DIR, 'pixel-report.md'), { force: true })
})
