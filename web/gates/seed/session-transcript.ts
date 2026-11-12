import { expect, type Page } from '@playwright/test'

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

async function isListed(page: Page, accountId: string): Promise<boolean> {
  const sessionFile = `${accountId}/${FILE}`
  const list = await page.request.get('/api/admin/sessions/list', {
    params: { anchor: 'uploaded', since_minutes: 525600, q: sessionFile, limit: 200 },
  })
  if (!list.ok()) throw new Error(`list sessions: ${list.status()}`)
  const { rows } = (await list.json()) as { rows: { session_file: string | null }[] }
  return rows.some((row) => row.session_file === sessionFile)
}

export async function ensureSessionTranscript(page: Page): Promise<string> {
  const me = await page.request.get('/api/me')
  if (!me.ok()) throw new Error(`me: ${me.status()}`)
  const { account_id } = (await me.json()) as { account_id: string }
  if (await isListed(page, account_id)) return account_id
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
  await expect
    .poll(() => isListed(page, account_id), {
      message: `${FILE} never appeared in /api/admin/sessions/list after its upload`,
      timeout: 30_000,
    })
    .toBe(true)
  return account_id
}

export async function seed(page: Page): Promise<{ path: string }> {
  const accountId = await ensureSessionTranscript(page)
  return { path: `/admin/sessions/${encodeURIComponent(accountId)}/${FILE}` }
}
