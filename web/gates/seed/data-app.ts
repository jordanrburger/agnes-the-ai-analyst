import type { Page } from '@playwright/test'

export const SLUG = 'gates-app'

export async function seed(page: Page): Promise<{ path: string }> {
  const existing = await page.request.get(`/api/data-apps/${SLUG}`)
  if (existing.status() === 404) {
    const made = await page.request.post('/api/data-apps', {
      data: { slug: SLUG, name: 'Gates app', description: 'Seeded by web/gates/seed/data-app.ts' },
    })
    if (made.status() !== 201 && made.status() !== 409)
      throw new Error(`create data app: ${made.status()} ${await made.text()}`)
  } else if (!existing.ok()) {
    throw new Error(`read data app: ${existing.status()}`)
  }
  return { path: `/apps/detail/${SLUG}` }
}
