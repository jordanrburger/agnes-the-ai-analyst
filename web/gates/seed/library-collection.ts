import type { Page } from '@playwright/test'

const SLUG = 'gates-collection'

export async function seed(page: Page): Promise<{ path: string }> {
  const existing = await page.request.get(`/api/library/collections/${SLUG}`)
  if (existing.status() === 404) {
    const made = await page.request.post('/api/collections', {
      data: {
        name: 'Gates collection',
        slug: SLUG,
        description: 'Seeded by web/gates/seed/library-collection.ts',
      },
    })
    if (made.status() !== 201)
      throw new Error(`create collection: ${made.status()} ${await made.text()}`)
    const { id } = (await made.json()) as { id: string }
    const upload = await page.request.post(`/api/collections/${id}/files`, {
      multipart: {
        files: {
          name: 'plan.dwg',
          mimeType: 'application/octet-stream',
          buffer: Buffer.from('plan'),
        },
        paths: 'Reports/2026/plan.dwg',
      },
    })
    if (upload.status() !== 201 && upload.status() !== 422)
      throw new Error(`upload: ${upload.status()} ${await upload.text()}`)
    const second = await page.request.post(`/api/collections/${id}/files`, {
      multipart: {
        files: {
          name: 'site.dwg',
          mimeType: 'application/octet-stream',
          buffer: Buffer.from('site'),
        },
      },
    })
    if (second.status() !== 201 && second.status() !== 422)
      throw new Error(`upload: ${second.status()} ${await second.text()}`)
  } else if (!existing.ok()) {
    throw new Error(`read collection: ${existing.status()}`)
  }
  return { path: `/library/${SLUG}` }
}
