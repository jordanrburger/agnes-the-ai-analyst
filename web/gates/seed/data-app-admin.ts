import type { Page } from '@playwright/test'
import { SLUG, seed as seedApp } from './data-app'

export async function seed(page: Page): Promise<{ path: string }> {
  await seedApp(page)
  return { path: `/admin/apps/${SLUG}` }
}
