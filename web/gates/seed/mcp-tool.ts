import type { Page } from '@playwright/test'
import { ensureConnection, TOOL_ID } from './mcp-connection'

export async function seed(page: Page): Promise<{ path: string }> {
  await ensureConnection(page)
  return { path: `/admin/mcp-tools/${TOOL_ID}/grants` }
}
