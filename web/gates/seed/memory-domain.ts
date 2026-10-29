import type { Page } from '@playwright/test'

const SLUG = 'gates-memory-domain'

export async function seed(page: Page): Promise<{ path: string }> {
  const made = await page.request.post('/api/admin/memory-domains', {
    data: {
      name: 'Gates memory domain',
      slug: SLUG,
      description: 'Seeded by web/gates/seed/memory-domain.ts',
    },
  })
  if (made.status() !== 201 && made.status() !== 409)
    throw new Error(`create memory domain: ${made.status()} ${await made.text()}`)
  return { path: `/memory/d/${SLUG}` }
}
