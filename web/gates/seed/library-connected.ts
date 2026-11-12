import type { Page } from '@playwright/test'

export async function seed(page: Page): Promise<void> {
  const marked = await page.request.post('/api/me/journey/use-anywhere')
  if (!marked.ok()) throw new Error(`mark use_anywhere: ${marked.status()}`)
}
