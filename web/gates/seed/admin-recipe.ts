import type { Page } from '@playwright/test'
import { seed as seedRecipe } from './recipe'

const SLUG = 'gates-detail-recipe'

export async function seed(page: Page): Promise<{ path: string }> {
  await seedRecipe(page)
  const list = await page.request.get('/api/admin/recipes')
  if (!list.ok()) throw new Error(`list recipes: ${list.status()}`)
  const id = ((await list.json()) as { id: string; slug: string }[]).find(
    (r) => r.slug === SLUG,
  )?.id
  if (!id) throw new Error(`recipe ${SLUG} not found after seeding`)
  return { path: `/admin/recipes/${id}` }
}
