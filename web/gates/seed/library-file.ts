import type { Page } from '@playwright/test'

const SLUG = 'gates-file-collection'

async function collectionId(page: Page): Promise<string> {
  const listed = await page.request.get('/api/collections')
  if (!listed.ok()) throw new Error(`list collections: ${listed.status()}`)
  const body = (await listed.json()) as { items?: { id: string; slug: string }[] }
  const found = body.items?.find((c) => c.slug === SLUG)
  if (found) return found.id
  const made = await page.request.post('/api/collections', {
    data: {
      name: 'Gates file collection',
      slug: SLUG,
      description: 'Seeded by web/gates/seed/library-file.ts',
    },
  })
  if (made.status() === 409) return collectionId(page)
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
  return id
}

export async function seed(page: Page): Promise<{ path: string }> {
  const id = await collectionId(page)
  const files = await page.request.get(`/api/collections/${id}/files`)
  if (!files.ok()) throw new Error(`list files: ${files.status()}`)
  const body = (await files.json()) as { files?: { file_id: string }[] }
  const first = body.files?.[0]
  if (!first) throw new Error('seeded collection has no file')
  return { path: `/library/${SLUG}/f/${first.file_id}` }
}
