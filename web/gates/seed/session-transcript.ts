import type { Page } from '@playwright/test'

const FILE = 'gate-transcript.jsonl'

const LINES = [
  {
    type: 'user',
    timestamp: '2025-12-29T09:00:00Z',
    message: { role: 'user', content: 'How many orders shipped last week?' },
  },
  {
    type: 'assistant',
    timestamp: '2025-12-29T09:00:05Z',
    message: {
      role: 'assistant',
      model: 'claude-sonnet-5-5',
      content: [{ type: 'text', text: 'About 1,200 orders shipped last week.' }],
    },
  },
]

export async function seed(page: Page): Promise<{ path: string }> {
  const me = await page.request.get('/api/me')
  if (!me.ok()) throw new Error(`me: ${me.status()}`)
  const { account_id } = (await me.json()) as { account_id: string }
  const upload = await page.request.post('/api/upload/sessions', {
    multipart: {
      file: {
        name: FILE,
        mimeType: 'application/x-ndjson',
        buffer: Buffer.from(LINES.map((l) => JSON.stringify(l)).join('\n') + '\n'),
      },
    },
  })
  if (!upload.ok()) throw new Error(`upload session: ${upload.status()}`)
  return { path: `/admin/sessions/${encodeURIComponent(account_id)}/${FILE}` }
}
