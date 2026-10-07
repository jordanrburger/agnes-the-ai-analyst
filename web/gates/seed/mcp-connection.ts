import type { Page } from '@playwright/test'

const SOURCE_NAME = 'gates_connection'
export const TOOL_ID = 'gates-connection-list'

export async function ensureConnection(page: Page): Promise<string> {
  const list = await page.request.get('/api/admin/mcp-sources')
  if (!list.ok()) throw new Error(`list MCP servers: ${list.status()}`)
  let sourceId = ((await list.json()) as { id: string; name: string }[]).find(
    (s) => s.name === SOURCE_NAME,
  )?.id
  if (!sourceId) {
    const made = await page.request.post('/api/admin/mcp-sources', {
      data: { name: SOURCE_NAME, transport: 'stdio', command: 'true', scope: 'shared' },
    })
    if (made.status() !== 201)
      throw new Error(`create MCP server: ${made.status()} ${await made.text()}`)
    sourceId = ((await made.json()) as { id: string }).id
  }
  const tool = await page.request.get(`/api/admin/mcp-tools/${TOOL_ID}`)
  if (tool.status() === 404) {
    const made = await page.request.post('/api/admin/mcp-tools', {
      data: {
        tool_id: TOOL_ID,
        source_id: sourceId,
        original_name: 'list_items',
        exposed_name: 'gates_list_items',
        mode: 'passthrough',
        description: 'Seeded by web/gates/seed/mcp-connection.ts',
      },
    })
    if (made.status() !== 201)
      throw new Error(`create MCP tool: ${made.status()} ${await made.text()}`)
  } else if (!tool.ok()) {
    throw new Error(`read MCP tool: ${tool.status()}`)
  }
  return sourceId
}

export async function seed(page: Page): Promise<{ path: string }> {
  return { path: `/connections/${await ensureConnection(page)}` }
}
