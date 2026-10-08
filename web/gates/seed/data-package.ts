import type { Page } from '@playwright/test'

const SLUG = 'gates-detail-package'

/** One package, shared with Everyone, so the detail page renders its sharing and delivery panels
 *  rather than only the two warning strips. Idempotent: serve.sh keeps DATA_DIR across runs.
 *
 *  Looked up by `slug` over the unfiltered list at the endpoint's maximum page (`limit=5000`: at
 *  the default 200 a long-lived instance could sort the row off the page and every re-run would
 *  then hit `409 slug_exists`), never by `?search=`: `DataPackagesRepository.list` matches `search` against
 *  `name ILIKE %...%` only, and this seed's slug (hyphenated) is not a substring of its
 *  human-readable name — searching by slug would never find the row this seed itself created,
 *  and every re-run would hit `409 slug_exists` trying to create it again. */
export async function ensurePackage(page: Page): Promise<{ id: string; slug: string }> {
  const list = await page.request.get('/api/admin/data-packages?limit=5000')
  if (!list.ok()) throw new Error(`list packages: ${list.status()}`)
  let id = ((await list.json()) as { id: string; slug: string }[]).find((p) => p.slug === SLUG)?.id
  if (!id) {
    const made = await page.request.post('/api/admin/data-packages', {
      data: {
        name: 'Gates detail package',
        slug: SLUG,
        description: 'Seeded by web/gates/seed/data-package.ts',
      },
    })
    if (made.status() !== 201)
      throw new Error(`create package: ${made.status()} ${await made.text()}`)
    id = ((await made.json()) as { id: string }).id
  }
  await shareWithEveryone(page, id)
  return { id, slug: SLUG }
}

export async function seed(page: Page): Promise<{ path: string }> {
  const { id } = await ensurePackage(page)
  return { path: `/admin/data-packages/${id}` }
}

/** Grant the seeded package to the seeded "Everyone" system group (`src/db.py::SYSTEM_EVERYONE_GROUP`)
 *  so the detail page's sharing panel has a real audience to render instead of its empty state.
 *  `POST /api/admin/grants` answers `409` for a grant that already exists — that is success here,
 *  not a failure to surface: what this seed needs is the grant existing, not this call being the one
 *  that created it. */
async function shareWithEveryone(page: Page, packageId: string): Promise<void> {
  const groups = await page.request.get('/api/admin/groups')
  if (!groups.ok()) throw new Error(`list groups: ${groups.status()}`)
  const everyone = ((await groups.json()) as { id: string; name: string }[]).find(
    (g) => g.name === 'Everyone',
  )
  if (!everyone) throw new Error('no "Everyone" group — was the system seed run?')
  const grant = await page.request.post('/api/admin/grants', {
    data: { group_id: everyone.id, resource_type: 'data_package', resource_id: packageId },
  })
  if (grant.status() !== 201 && grant.status() !== 409) {
    throw new Error(`share package: ${grant.status()} ${await grant.text()}`)
  }
}
