import type { Page } from '@playwright/test'

export async function seed(_page: Page): Promise<{ path: string }> {
  return { path: '/marketplace/curated/agnes-builtin/agnes-analyst' }
}
