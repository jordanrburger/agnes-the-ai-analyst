import type { Page } from '@playwright/test'

const SLUG = 'gates-detail-recipe'

export async function seed(page: Page): Promise<{ path: string }> {
  const made = await page.request.post('/api/admin/recipes', {
    data: {
      slug: SLUG,
      title: 'Gates detail recipe',
      description: 'Seeded by web/gates/seed/recipe.ts',
      sql_template:
        'SELECT order_date, SUM(amount) AS revenue\nFROM orders\nGROUP BY 1\nORDER BY 1',
      status: 'prod',
    },
  })
  if (made.status() !== 201 && made.status() !== 409) {
    throw new Error(`create recipe: ${made.status()} ${await made.text()}`)
  }
  return { path: `/catalog/r/${SLUG}` }
}
