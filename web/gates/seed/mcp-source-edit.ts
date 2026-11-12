import type { Page } from '@playwright/test'
import { ensureConnection } from './mcp-connection'

export async function seed(page: Page): Promise<{ path: string }> {
  return { path: `/admin/mcp-sources/${await ensureConnection(page)}/edit` }
}
