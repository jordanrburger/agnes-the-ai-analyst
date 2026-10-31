import { test } from '@playwright/test'
import { ensurePackage } from './seed/data-package'
import { clientNavigate, ensureUser, openPage, setClientNavigation, viewAs } from './lib/navigation'

const OUT = process.env.SHOTS_DIR ?? '/tmp/shots'
const TAG = process.env.SHOTS_TAG ?? 'after'
const SET = process.env.SHOTS_SET ?? ''

test('shots', async ({ page }) => {
  test.setTimeout(300_000)
  await page.setViewportSize({ width: 1280, height: 760 })
  await setClientNavigation(page, true)
  const member = await ensureUser(page, 'nav-smoke-member@example.com')
  const { id } = await ensurePackage(page)
  const shoot = async (name: string, target: string) => {
    await openPage(page, '/home')
    await clientNavigate(page, target)
    await page.waitForTimeout(1500)
    await page.screenshot({ path: `${OUT}/${name}-${TAG}.png` })
  }
  if (SET.includes('404')) {
    await shoot('404-unknown-id', '/catalog/p/nav-smoke-missing')
    await shoot('404-unknown-path', '/catalog/nav-smoke-missing')
  }
  if (SET.includes('403')) {
    const paused = await page.request.post('/api/me/elevation', { data: { paused: true } })
    if (!paused.ok()) throw new Error('pause')
    await shoot('403-admin-paused', '/admin/users')
    await page.request.post('/api/me/elevation', { data: { paused: false } })
    await viewAs(page, member)
    await shoot('403-not-shared', '/catalog/p/nav-smoke-private')
    await shoot('403-bridge', `/admin/data-packages/${id}`)
    await shoot('403-view-as', '/admin/users')
  }
})
