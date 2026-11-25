import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const composer = (page: Page) => page.getByRole('textbox', { name: 'Message' })

const openChat = async (page: Page) => {
  await page.goto('/chat')
  await expect(composer(page)).toBeVisible()
}

const send = async (page: Page, text: string) => {
  await composer(page).fill(text)
  await composer(page).press('Enter')
}

const isToken = (payload: string | Buffer) => {
  try {
    return (JSON.parse(String(payload)) as { type?: unknown }).type === 'token'
  } catch {
    return false
  }
}

const sessionOf = (page: Page) => new URL(page.url()).searchParams.get('session')

test.describe('chat on the scripted engine', () => {
  test.describe.configure({ mode: 'serial' })

  test('a sent question streams its answer into the transcript', async ({ page }) => {
    await openChat(page)
    await send(page, 'longanswer')
    await expect(
      page.getByRole('log', { name: 'Messages' }).getByText('longanswer', { exact: true }),
    ).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Section 1', exact: true })).toBeVisible({
      timeout: 30_000,
    })
    await expect.poll(() => sessionOf(page)).not.toBeNull()
    await expect(page.getByRole('heading', { name: 'Section 30', exact: true })).toBeVisible({
      timeout: 30_000,
    })
  })

  test('a reload replays the transcript of the open conversation', async ({ page }) => {
    await openChat(page)
    await send(page, 'markdown')
    await expect.poll(() => sessionOf(page), { timeout: 30_000 }).not.toBeNull()
    const session = sessionOf(page)
    const log = page.getByRole('log', { name: 'Messages' })
    await expect(log.getByText('Two tables registered.')).toBeVisible({ timeout: 30_000 })
    await expect(page.getByRole('button', { name: 'Stop' })).toBeHidden({ timeout: 15_000 })
    await page.reload()
    await expect(composer(page)).toBeVisible()
    expect(sessionOf(page)).toBe(session)
    await expect(log.getByText('markdown', { exact: true })).toBeVisible()
    await expect(log.getByText('Two tables registered.')).toBeVisible()
  })

  test('Stop ends a running answer before it finishes', async ({ page }) => {
    const streaming = new Promise<void>((resolve) => {
      page.on('websocket', (socket) =>
        socket.on('framereceived', ({ payload }) => {
          if (isToken(payload)) resolve()
        }),
      )
    })
    await openChat(page)
    await send(page, 'longanswer')
    await streaming
    const stop = page.getByRole('button', { name: 'Stop' })
    await expect(stop).toBeVisible()
    await stop.click()
    await expect(stop).toBeHidden({ timeout: 15_000 })
    await expect(page.getByText(/^(Stopped|This answer was stopped\.)$/).first()).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Section 30', exact: true })).toBeHidden()
  })

  test('an approval card holds the turn until it is approved', async ({ page }) => {
    await openChat(page)
    await send(page, 'approval')
    const allow = page.getByRole('button', { name: 'Delete', exact: true })
    await expect(allow).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText('Done — scratch space cleared.')).toBeHidden()
    await allow.click()
    await expect(page.getByText('Done — scratch space cleared.')).toBeVisible({ timeout: 30_000 })
  })
})
