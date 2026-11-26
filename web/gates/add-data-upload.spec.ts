import { expect, test } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled } from './lib/render'

const manifest = loadManifest()
const PATH = '/admin/data-sources'
const entry = manifest.pages.find((p) => p.path === PATH)!

test('Upload a file in the CSV pane opens the Library upload window', async ({ page }) => {
  await gotoSettled(page, PATH, entry)
  await page
    .getByRole('button', { name: '+ Add source' })
    .or(page.getByRole('link', { name: 'Add source', exact: true }))
    .first()
    .click()
  await page.getByText('CSV / files', { exact: true }).click()
  await page
    .getByRole('link', { name: 'Upload a file', exact: true })
    .or(page.getByRole('button', { name: 'Upload a file', exact: true }))
    .click()
  await page.waitForURL((url) => url.pathname === '/library')
  const dialog = page.getByRole('dialog', { name: 'Upload files' })
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect.poll(() => new URL(page.url()).searchParams.has('upload')).toBe(false)
})

test('Add source groups Drive and SharePoint by provider and opens the chosen connection form', async ({
  page,
}) => {
  let nativeDrive = true
  let documentTypes = ['google_drive_documents', 'sharepoint_documents']
  const writes: string[] = []
  page.on('request', (request) => {
    if (
      request.method() !== 'GET' &&
      new URL(request.url()).pathname.startsWith('/api/admin/source-connections')
    ) {
      writes.push(request.method())
    }
  })
  await page.route('**/api/admin/data-sources/overview', async (route) => {
    const response = await route.fetch()
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        google_drive_available: nativeDrive,
        available_document_source_types: documentTypes,
      },
    })
  })
  const picker = page.getByRole('dialog', { name: 'Add source' })
  const source = picker.getByRole('radiogroup', { name: 'Source', exact: true })
  const method = picker.getByRole('radiogroup', { name: 'Connection method' })
  const next = picker.getByRole('button', { name: 'Continue' })
  const save = picker.getByRole('button', { name: 'Save draft' })
  const drive = /^Google Drive\b/
  const sharePoint = /^SharePoint\b/
  const driveSetup = 'Connect a Google Drive folder'
  const sharePointSetup = 'Connect SharePoint'

  await gotoSettled(page, PATH, entry)
  await page.getByRole('link', { name: 'Add source', exact: true }).first().click()
  await expect(source.getByRole('radio', { name: drive })).toHaveCount(1)
  await expect(source.getByRole('radio', { name: sharePoint })).toHaveCount(1)

  const providers = [
    {
      provider: drive,
      reader: /^Use each reader['’]s Google account/,
      field: 'Google OAuth client ID',
      native: /^Use a service account/,
      setup: driveSetup,
    },
    {
      provider: sharePoint,
      reader: /^Use an existing SharePoint folder/,
      field: 'Microsoft Entra application ID',
      native: /^Connect a SharePoint tenant/,
      setup: sharePointSetup,
    },
  ]
  for (const { provider, reader, field, native, setup } of providers) {
    await source.getByRole('radio', { name: provider }).click()
    await next.click()
    await expect(method).toBeVisible()
    await expect(method.getByRole('radio', { checked: true })).toHaveCount(0)
    await next.click()
    await expect(picker.getByText('Choose a connection method.')).toBeVisible()
    await method.getByRole('radio', { name: reader }).click()
    await next.click()
    await expect(picker.getByLabel(field, { exact: true })).toBeVisible()
    await expect(save).toBeVisible()

    await picker.getByRole('button', { name: 'Back' }).click()
    await expect(method.getByRole('radio', { name: reader })).toBeChecked()
    await method.getByRole('radio', { name: native }).click()
    await next.click()
    await expect(page.getByRole('dialog', { name: setup })).toBeVisible()
    await page.goto(`${PATH}?add=1`)
  }

  nativeDrive = false
  await page.reload()
  await source.getByRole('radio', { name: drive }).click()
  await next.click()
  await expect(picker.getByLabel('Google OAuth client ID', { exact: true })).toBeVisible()
  await expect(method).toBeHidden()

  nativeDrive = true
  documentTypes = []
  await page.reload()
  await source.getByRole('radio', { name: drive }).click()
  await next.click()
  await expect(page.getByRole('dialog', { name: driveSetup })).toBeVisible()

  for (const [search, setup] of [
    ['drive=new', driveSetup],
    ['add=google_drive', driveSetup],
    ['sharepoint=new', sharePointSetup],
    ['add=sharepoint', sharePointSetup],
  ]) {
    await page.goto(`${PATH}?${search}`)
    await expect(page.getByRole('dialog', { name: setup })).toBeVisible()
    await expect(picker).toBeHidden()
  }
  expect(writes).toEqual([])
})
