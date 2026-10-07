import type { Page } from '@playwright/test'

const TABLE_ID = 'gates_detail_table'

export async function seed(page: Page): Promise<{ path: string }> {
  const existing = await page.request.get(`/api/catalog/tables/${TABLE_ID}`)
  if (existing.status() === 404) {
    const made = await page.request.post('/api/admin/register-table', {
      data: {
        name: TABLE_ID,
        source_type: 'keboola',
        bucket: 'in.c-gates',
        source_table: TABLE_ID,
        query_mode: 'local',
        description: 'Seeded by web/gates/seed/table.ts',
      },
    })
    if (made.status() !== 201 && made.status() !== 409)
      throw new Error(`register table: ${made.status()} ${await made.text()}`)
  } else if (!existing.ok()) {
    throw new Error(`read table: ${existing.status()}`)
  }
  return { path: `/catalog/t/${TABLE_ID}` }
}
