import type { Page } from '@playwright/test'
import { seed as seedApp } from './data-app'

export async function seed(page: Page): Promise<{ path: string }> {
  const { path } = await seedApp(page)
  return { path: path.replace('/apps/detail/', '/apps/view/') }
}
