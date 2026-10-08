import type { Page } from '@playwright/test'

import { ensurePackage } from './data-package'

export async function seed(page: Page): Promise<{ path: string }> {
  const { slug } = await ensurePackage(page)
  return { path: `/catalog/p/${slug}` }
}
