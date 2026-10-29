import type { Page } from '@playwright/test'

const NAME = 'Gates builder agent'

interface AgentRow {
  id: string
  name: string
}

const isAgentRow = (value: unknown): value is AgentRow =>
  typeof value === 'object' &&
  value !== null &&
  'id' in value &&
  typeof value.id === 'string' &&
  'name' in value &&
  typeof value.name === 'string'

const rowsOf = (body: unknown): AgentRow[] => {
  const list =
    typeof body === 'object' && body !== null && 'agents' in body && Array.isArray(body.agents)
      ? body.agents
      : Array.isArray(body)
        ? body
        : []
  return list.filter(isAgentRow)
}

export async function ensureAgent(page: Page): Promise<string> {
  const listed = await page.request.get('/api/v1/agents')
  if (!listed.ok()) throw new Error(`list agents: ${listed.status()} ${await listed.text()}`)
  const found = rowsOf(await listed.json()).find((row) => row.name === NAME)
  if (found) return found.id
  const made = await page.request.post('/api/v1/agents', {
    data: {
      name: NAME,
      role: 'Seeded by web/gates/seed/agent-builder.ts',
      instructions: 'Answer questions about the seeded data.',
      tone: 'concise',
      greeting: 'Hi! How can I help?',
      status: 'draft',
    },
  })
  if (!made.ok()) throw new Error(`create agent: ${made.status()} ${await made.text()}`)
  const created: unknown = await made.json()
  if (!isAgentRow(created)) throw new Error(`create agent: unexpected body ${JSON.stringify(created)}`)
  return created.id
}

export async function seed(page: Page): Promise<{ path: string }> {
  return { path: `/agents/build?open=${encodeURIComponent(await ensureAgent(page))}` }
}
