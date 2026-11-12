import type { Page } from '@playwright/test'

export async function seed(page: Page): Promise<{ path: string }> {
  const list = await page.request.get('/api/users')
  if (!list.ok()) throw new Error(`list users: ${list.status()}`)
  const users = (await list.json()) as { id: string; email: string }[]
  const first = [...users].sort((a, b) => a.email.localeCompare(b.email))[0]
  if (!first) throw new Error('no user on the gate instance')
  return { path: `/admin/adoption/users/${first.id}` }
}
