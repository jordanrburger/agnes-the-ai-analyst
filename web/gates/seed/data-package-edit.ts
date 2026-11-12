import type { Page } from '@playwright/test'

import { ensurePackage } from './data-package'

export async function seed(page: Page): Promise<{ path: string }> {
  const { id } = await ensurePackage(page)
  return { path: `/admin/data-packages/${id}/edit` }
}
