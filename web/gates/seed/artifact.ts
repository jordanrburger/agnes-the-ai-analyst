import type { Page } from '@playwright/test'

export async function seed(page: Page): Promise<{ path: string }> {
  const created = await page.request.post('/api/artifacts', {
    data: { markdown: '# Gate artifact\n\nA page the gates render.' },
  })
  if (!created.ok()) throw new Error(`create artifact: ${created.status()}`)
  const body: unknown = await created.json()
  const id = typeof body === 'object' && body !== null && 'id' in body ? body.id : null
  if (typeof id !== 'string') throw new Error('create artifact: no id')
  return { path: `/artifacts/${id}` }
}
