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
  await expect(page.getByRole('columnheader', { name: 'Decision' })).toHaveCount(0)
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

test('a refused report shows a readable reason, not the raw server answer', async ({ page }) => {
  await stubRatings(page, 200, { total: 2, offset: 0, limit: 50, rows: ROWS })
  await page.route('**/api/me/sessions/ratings/chat/*/report', (route) =>
    route.fulfill({
      status: 422,
      json: {
        detail: [
          {
            type: 'string_too_long',
            loc: ['body', 'reason'],
            msg: 'String should have at most 8000 characters',
            input: 'AAAAAAAA',
          },
        ],
      },
    }),
  )
  await page.goto('/me/activity?view=ratings')

  await page
    .getByRole('row', { name: /rated-chat/ })
    .getByRole('button')
    .click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('textbox')).toHaveAttribute('maxlength', '8000')
  await dialog.getByRole('textbox').fill('reason')
  await dialog.getByRole('button').last().click()

  const toast = page.getByText(/Could not send the report/)
  await expect(toast).toContainText('at most 8000')
  await expect(toast).not.toContainText('[{')
  await expect(toast).not.toContainText('AAAA')
})

test('the Ratings search asks the server and lists only what it returns', async ({ page }) => {
  const asked: (string | null)[] = []
  await page.route('**/api/me/sessions/ratings?*', (route) => {
    const q = new URL(route.request().url()).searchParams.get('q')
    asked.push(q)
    const rows = q ? ROWS.filter((row) => row.thread_id.includes(q)) : ROWS
    return route.fulfill({ status: 200, json: { total: rows.length, offset: 0, limit: 50, rows } })
  })
  await page.goto('/me/activity?view=ratings')
  await expect(page.getByRole('row', { name: /rated-chat/ })).toHaveCount(1)

  await page.getByRole('searchbox', { name: /^Search rating/ }).fill('chat')

  await expect(page.getByRole('row', { name: /rated-analyst/ })).toHaveCount(0)
  await expect(page.getByRole('row', { name: /rated-chat/ })).toHaveCount(1)
  expect(asked).toContain('chat')
  await expect(page).toHaveURL(/ratings_q=chat/)
})

test('the admin Ratings list searches by thread id on the server', async ({ page }) => {
  const asked: (string | null)[] = []
  await page.route('**/api/admin/session-analysis/sensitivity?*', (route) =>
    route.fulfill({
      status: 200,
      json: {
        enabled: true,
        can_override: true,
        days: 30,
        counts: {},
        overridden: 0,
        purged: 0,
        unclassified: 0,
        held: [],
      },
    }),
  )
  await page.route('**/api/admin/session-analysis/sensitivity/ratings?*', (route) => {
    const q = new URL(route.request().url()).searchParams.get('q')
    asked.push(q)
    const rows = q ? ROWS.filter((row) => row.thread_id.includes(q)) : ROWS
    return route.fulfill({ status: 200, json: { total: rows.length, offset: 0, limit: 50, rows } })
  })
  await page.goto('/admin/session-analysis?view=sensitivity')
  await expect(page.getByRole('row', { name: /rated-chat/ })).toHaveCount(1)

  await page.getByRole('searchbox', { name: /^Search rating/ }).fill('chat')

  await expect(page.getByRole('row', { name: /rated-analyst/ })).toHaveCount(0)
  expect(asked).toContain('chat')
  await expect(page).toHaveURL(/ratings_q=chat/)
})
