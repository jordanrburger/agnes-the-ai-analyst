import type { Page } from '@playwright/test'

const SLUG = 'gates_model'
const OBJECT_PATH = `/semantic-layer/${SLUG}/dataset:orders`

const DOCUMENT = [
  "version: '0.2.0.dev0'",
  'semantic_model:',
  `  - name: ${SLUG}`,
  '    datasets:',
  '      - name: orders',
  '        description: Seeded by web/gates/seed/semantic-object.ts',
  '        source: db.public.orders',
  '        fields:',
  '          - name: order_id',
  '            expression:',
  '              dialects:',
  '                - dialect: ANSI_SQL',
  '                  expression: order_id',
  '            description: Order identifier',
  '',
].join('\n')

export async function ensureSemanticModel(page: Page): Promise<string> {
  const existing = await page.request.get(`/api/semantic-models/${SLUG}/objects/dataset:orders`)
  if (existing.ok()) return OBJECT_PATH
  if (existing.status() !== 404)
    throw new Error(`read semantic object: ${existing.status()} ${await existing.text()}`)
  const made = await page.request.post('/api/admin/semantic-models', {
    data: { document: DOCUMENT },
  })
  if (made.status() !== 201)
    throw new Error(`create semantic model: ${made.status()} ${await made.text()}`)
  return OBJECT_PATH
}

export async function seed(page: Page): Promise<{ path: string }> {
  return { path: await ensureSemanticModel(page) }
}
