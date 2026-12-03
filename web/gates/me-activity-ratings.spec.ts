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

test('a wrong rating is reported with a reason and the row then shows it was reported', async ({
  page,
}) => {
  await stubRatings(page, 200, { total: 2, offset: 0, limit: 50, rows: ROWS })
  const posted: unknown[] = []
  await page.route('**/api/me/sessions/ratings/chat/*/report', (route) => {
    posted.push(route.request().postDataJSON())
    return route.fulfill({
      status: 201,
      json: { id: 'iss_1', number: 7, source: 'chat', thread_id: 'rated-chat' },
    })
  })
  await page.goto('/me/activity?view=ratings')

  const analystRow = page.getByRole('row', { name: /rated-analyst/ })
  const chatRow = page.getByRole('row', { name: /rated-chat/ })
  const dialog = page.getByRole('dialog')
  const confirm = dialog.getByRole('button').last()
  await analystRow.getByRole('button').click()
  await dialog.getByRole('textbox').fill('reason-a')
  await page.keyboard.press('Escape')
  await chatRow.getByRole('button').click()
  await expect(confirm).toBeDisabled()
  await dialog.getByRole('textbox').fill('reason-b')
  await confirm.click()

  await expect(chatRow.getByRole('button')).toHaveCount(0)
  await expect(analystRow.getByRole('button')).toHaveCount(1)
  expect(posted).toEqual([{ reason: 'reason-b' }])
})
