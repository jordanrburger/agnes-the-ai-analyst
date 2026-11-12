import type { Page } from '@playwright/test'

const GATE_ASSISTANT_WS = '/_gate-studio-assistant'

export async function seed(page: Page): Promise<{ path: string }> {
  await page.route('**/api/chat/sessions', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ json: { id: 'gate-studio', ws_url: GATE_ASSISTANT_WS } })
      : route.continue(),
  )
  await page.routeWebSocket(`**${GATE_ASSISTANT_WS}`, () => undefined)
  return { path: '/admin/studio/skill' }
}
