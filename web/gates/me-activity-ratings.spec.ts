import { expect, test, type Page } from '@playwright/test'

const rating = (source: string, threadId: string, categories: Record<string, unknown>) => ({
  source,
  thread_id: threadId,
  decision: 'normal',
  status: 'ok',
  provider: 'builtin',
  rated_at: '2026-01-01T10:00:00Z',
  user_id: 'u1',
  versions: {},
  categories,
})

const ROWS = [
  rating('analyst', 'rated-analyst', {
    mnpi: { score: 81.5, decision: 'yes' },
    pii: { score: null, decision: 'no' },
  }),
  rating('chat', 'rated-chat', { mnpi: { score: 3, decision: 'no' } }),
]

const stubRatings = (page: Page, status: number, json: unknown) =>
  page.route('**/api/me/sessions/ratings*', (route) => route.fulfill({ status, json }))

test('the Ratings view lists each rating with one cell per category', async ({ page }) => {
  await stubRatings(page, 200, { total: 2, offset: 0, limit: 50, rows: ROWS })
  await page.goto('/me/activity?view=ratings')

  for (const row of ROWS) {
    await expect(
      page.getByRole('row', { name: new RegExp(row.thread_id) }).getByRole('listitem'),
    ).toHaveCount(Object.keys(row.categories).length)
  }
})

test('the Ratings view shows one note when the instance does not rate sessions', async ({
  page,
}) => {
  await stubRatings(page, 404, { detail: { error: 'session_sensitivity_disabled' } })
  await page.goto('/me/activity?view=ratings')

  await expect(page.getByRole('status')).toHaveCount(1)
  await expect(page.getByRole('table')).toHaveCount(0)
})
