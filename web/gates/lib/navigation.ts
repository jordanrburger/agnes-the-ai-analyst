import { expect, type Page } from '@playwright/test'

type Marked = Window & { agnesNavSmoke?: string }

export async function setClientNavigation(page: Page, on: boolean | null): Promise<void> {
  const saved = await page.request.post('/api/admin/server-config', {
    data: { sections: { instance: { client_navigation: on } } },
  })
  if (!saved.ok()) throw new Error(`set client_navigation: ${saved.status()} ${await saved.text()}`)
}

export async function openPage(page: Page, path: string): Promise<void> {
  await page.goto(path)
  await expect(page.locator('#agnes-spa main, #agnes-spa h1').first()).toBeVisible()
  await markDocument(page)
}

export async function markDocument(page: Page): Promise<void> {
  await page.evaluate(() => {
    ;(window as Marked).agnesNavSmoke = crypto.randomUUID()
  })
}

export async function sameDocument(page: Page): Promise<boolean> {
  return page.evaluate(() => Boolean((window as Marked).agnesNavSmoke))
}

export async function clientNavigate(page: Page, href: string): Promise<void> {
  await page.evaluate((target) => {
    window.history.pushState(window.history.state, '', target)
    window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }))
  }, href)
}

export async function expireSession(page: Page): Promise<void> {
  await page.route('**/api/**', (route) =>
    route.fulfill({
      status: 401,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Not authenticated' }),
    }),
  )
}

export async function signBackIn(page: Page): Promise<void> {
  await page.unroute('**/api/**')
}

export async function ensureUser(page: Page, email: string): Promise<string> {
  const listed = await page.request.get('/api/users')
  if (!listed.ok()) throw new Error(`list users: ${listed.status()}`)
  const found = ((await listed.json()) as { id: string; email: string }[]).find(
    (u) => u.email === email,
  )
  if (found) return found.id
  const made = await page.request.post('/api/users', { data: { email, name: 'Nav smoke member' } })
  if (made.status() !== 201) throw new Error(`create user: ${made.status()} ${await made.text()}`)
  return ((await made.json()) as { id: string }).id
}

async function csrfFetch(page: Page, path: string, body?: unknown): Promise<number> {
  return page.evaluate(
    async ({ target, payload }) => {
      const boot = document.getElementById('agnes-bootstrap')?.textContent ?? '{}'
      const token = (JSON.parse(boot) as { csrf_token?: string }).csrf_token ?? ''
      const answer = await fetch(target, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'x-csrf-token': token },
        body: payload === undefined ? undefined : JSON.stringify(payload),
      })
      return answer.status
    },
    { target: path, payload: body },
  )
}

export async function viewAs(page: Page, userId: string): Promise<void> {
  await openPage(page, '/home')
  const status = await csrfFetch(page, '/api/admin/view-as', { user_id: userId, next: '/home' })
  if (status !== 200) throw new Error(`view-as: ${status}`)
}

export async function exitViewAs(page: Page): Promise<void> {
  await openPage(page, '/home')
  await csrfFetch(page, '/admin/view-as/exit')
}
