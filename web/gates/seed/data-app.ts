import type { Page } from '@playwright/test'

const SLUG = 'gates-linked-app'

export async function seed(page: Page): Promise<{ path: string }> {
  const existing = await page.request.get(`/api/data-apps/${SLUG}`)
  if (existing.status() === 404) {
    const made = await page.request.post('/api/data-apps', {
      data: {
        slug: SLUG,
        name: 'Gates linked app',
        description: 'Seeded by web/gates/seed/data-app.ts',
        repo_mode: 'linked',
        external_url: 'https://example.com/app',
      },
    })
    if (!made.ok()) throw new Error(`create data app: ${made.status()} ${await made.text()}`)
  } else if (!existing.ok()) {
    throw new Error(`read data app: ${existing.status()}`)
  }
  return { path: `/apps/detail/${SLUG}` }
}
