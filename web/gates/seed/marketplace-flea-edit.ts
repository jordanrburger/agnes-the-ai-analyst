import type { Page } from '@playwright/test'

import { seed as seedFlea } from './marketplace-flea'

export async function seed(page: Page): Promise<{ path: string }> {
  const { path } = await seedFlea(page)
  return { path: `${path}/edit` }
}
