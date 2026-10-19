import { expect, test, type Page } from '@playwright/test'

const ROW_COUNT = 30
const VIEWPORTS = [
  { name: 'desktop', width: 1280, height: 800 },
  { name: 'phone', width: 390, height: 844 },
]

const chatRow = (index: number) => ({
  agent_id: null,
  agent_initials: 'A',
  agent_key: 'default',
  agent_kind: 'default',
  agent_label: 'Agnes',
  archived: false,
  href: `/chat?session=bulk-${index}`,
  id: `bulk-${index}`,
  owned: true,
  pinned: false,
  search: `bulk chat ${index}`,
  shared: false,
  status: 'active',
  surface: 'chat',
  surface_label: 'Chat',
  title: `Bulk chat ${index}`,
  unattended: false,
  updated_iso: '2026-01-01T11:00:00Z',
})

const serveManyChats = async (page: Page) => {
  await page.route('**/api/chat/overview*', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    const rows = Array.from({ length: ROW_COUNT }, (_, index) => chatRow(index))
    await route.fulfill({
      response,
      json: { ...body, rows, counts: { ...body.counts, active: ROW_COUNT, all: ROW_COUNT } },
    })
  })
}

for (const viewport of VIEWPORTS) {
  test(`BulkBar leaves the last row clickable at ${viewport.name}`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await serveManyChats(page)
    await page.goto('/chats')

    const lastCheckbox = page.getByRole('checkbox', { name: `Select Bulk chat ${ROW_COUNT - 1}` })
    await page.getByRole('checkbox', { name: 'Select Bulk chat 0' }).check()
    await expect(page.getByRole('group', { name: 'Actions for selected chats' })).toBeVisible()

    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))

    const rowBox = await lastCheckbox.locator('xpath=ancestor::tr').boundingBox()
    const barBox = await page.locator('.bulk-bar__card').boundingBox()
    expect(rowBox).not.toBeNull()
    expect(barBox).not.toBeNull()
    expect(rowBox!.y + rowBox!.height).toBeLessThanOrEqual(barBox!.y)

    await lastCheckbox.click({ trial: true })
    await lastCheckbox.check()
    await expect(page.getByText('2 selected')).toBeVisible()
  })
}
