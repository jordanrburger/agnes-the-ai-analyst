import type { Page } from '@playwright/test'

const TITLE = 'Gate artifact'

function idOf(body: unknown): string | null {
  return typeof body === 'object' && body !== null && 'id' in body && typeof body.id === 'string'
    ? body.id
    : null
}

async function findArtifact(page: Page): Promise<string | null> {
  const listed = await page.request.get('/api/artifacts')
  if (!listed.ok()) throw new Error(`list artifacts: ${listed.status()}`)
  const body: unknown = await listed.json()
  const rows = typeof body === 'object' && body !== null && 'data' in body ? body.data : null
  if (!Array.isArray(rows)) throw new Error('list artifacts: no data')
  const row: unknown = rows.find(
    (r: unknown) => typeof r === 'object' && r !== null && 'title' in r && r.title === TITLE,
  )
  return idOf(row)
}

export async function ensureArtifact(page: Page): Promise<string> {
  const found = await findArtifact(page)
  if (found) return found
  const created = await page.request.post('/api/artifacts', {
    data: { markdown: `# ${TITLE}\n\nA page the gates render.` },
  })
  if (!created.ok()) throw new Error(`create artifact: ${created.status()}`)
  const id = idOf(await created.json())
  if (!id) throw new Error('create artifact: no id')
  return id
}

export async function seed(page: Page): Promise<{ path: string }> {
  return { path: `/artifacts/${await ensureArtifact(page)}` }
}
