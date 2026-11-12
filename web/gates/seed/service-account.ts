import type { Page } from '@playwright/test'

const SLUG = 'gate-sync'

export async function seed(page: Page): Promise<{ path: string }> {
  const list = await page.request.get('/api/admin/service-accounts')
  if (!list.ok()) throw new Error(`list service accounts: ${list.status()}`)
  const accounts = (await list.json()) as { id: string; email: string }[]
  const existing = accounts.find((account) => account.email === `${SLUG}@service.local`)
  if (existing) return { path: `/admin/service-accounts/${existing.id}` }
  const created = await page.request.post('/api/admin/service-accounts', {
    data: { name: 'Gate sync', slug: SLUG, purpose: 'Nightly row rules sync' },
  })
  if (!created.ok()) throw new Error(`create service account: ${created.status()}`)
  const account = (await created.json()) as { id: string }
  return { path: `/admin/service-accounts/${account.id}` }
}
