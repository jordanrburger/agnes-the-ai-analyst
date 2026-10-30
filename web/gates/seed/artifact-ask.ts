import type { Page } from '@playwright/test'
import { seed as seedArtifact } from './artifact'

export async function seed(page: Page): Promise<{ path: string }> {
  const { path } = await seedArtifact(page)
  return { path: `${path}/ask` }
}
