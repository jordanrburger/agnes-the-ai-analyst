import type { Page } from '@playwright/test'
import { ensureSemanticModel } from './semantic-object'

export async function seed(page: Page): Promise<{ path: string }> {
  const objectPath = await ensureSemanticModel(page)
  return { path: objectPath.slice(0, objectPath.lastIndexOf('/')) }
}
