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
  let nativeSharePoint = true
  let documentTypes = ['google_drive_documents', 'sharepoint_documents']
  const overviewPath = '/api/admin/data-sources/overview'
  const writes: string[] = []
  let sourcesDocumentLoads = 0
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (request.resourceType() === 'document' && path === PATH) sourcesDocumentLoads += 1
    if (request.method() !== 'GET' && path.startsWith('/api/admin/source-connections')) {
      writes.push(request.method())
    }
  })
  await page.route(`**${overviewPath}`, async (route) => {
    const response = await route.fetch()
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        google_drive_available: nativeDrive,
        sharepoint_available: nativeSharePoint,
        available_document_source_types: documentTypes,
      },
    })
  })
  const addSource = page.getByRole('link', { name: 'Add source', exact: true }).first()
  const picker = page.getByRole('dialog', { name: 'Add source' })
  const source = picker.getByRole('radiogroup', { name: 'Source', exact: true })
  const method = picker.getByRole('radiogroup', { name: 'Connection method' })
  const next = picker.getByRole('button', { name: 'Continue', exact: true })
  const back = picker.getByRole('button', { name: 'Back' })
  const save = picker.getByRole('button', { name: 'Save draft' })
  const discard = picker.getByRole('button', { name: 'Discard draft and continue' })
  const draft = picker.getByLabel('Connection name', { exact: true })
  const drive = /^Google Drive\b/
  const sharePoint = /^SharePoint\b/
  const driveSetup = 'Connect a Google Drive folder'
  const sharePointSetup = 'Connect SharePoint'
  const reopenPicker = async () => {
    const overview = page.waitForResponse(
      (response) => response.ok() && new URL(response.url()).pathname === overviewPath,
    )
    await picker.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(picker).toBeHidden()
    await overview
    await addSource.click()
    await expect(source).toBeVisible()
  }

  await gotoSettled(page, PATH, entry)
  await addSource.click()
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
    await method.getByRole('radio', { name: native }).click()
    await expect(next).toBeVisible()
    await expect(discard).toBeHidden()
    await method.getByRole('radio', { name: reader }).click()
    await next.click()
    await expect(picker.getByLabel(field, { exact: true })).toBeVisible()
    await expect(save).toBeVisible()
    await draft.fill('Unsaved handbook')

    await back.click()
    await expect(method.getByRole('radio', { name: reader })).toBeChecked()
    await method.getByRole('radio', { name: native }).click()
    await expect(discard).toBeVisible()
    await expect(next).toBeHidden()
    await expect(page.getByRole('dialog', { name: setup })).toBeHidden()
    await method.getByRole('radio', { name: reader }).click()
    await next.click()
    await expect(draft).toHaveValue('Unsaved handbook')
    await back.click()
    await method.getByRole('radio', { name: native }).click()
    await discard.click()
    await expect(page.getByRole('dialog', { name: setup })).toBeVisible()
    await page.goto(`${PATH}?add=1`)
  }

  const documentLoadsBeforeCapabilityChanges = sourcesDocumentLoads
  nativeDrive = false
  nativeSharePoint = false
  await reopenPicker()
  for (const { provider, field } of providers) {
    await source.getByRole('radio', { name: provider }).click()
    await next.click()
    await expect(picker.getByLabel(field, { exact: true })).toBeVisible()
    await expect(method).toBeHidden()
    await back.click()
  }

  nativeDrive = true
  documentTypes = []
  await reopenPicker()
  await expect(source.getByRole('radio', { name: sharePoint })).toHaveCount(0)
  await source.getByRole('radio', { name: drive }).click()
  await next.click()
  await expect(page.getByRole('dialog', { name: driveSetup })).toBeVisible()
  expect(sourcesDocumentLoads).toBe(documentLoadsBeforeCapabilityChanges)

  nativeSharePoint = true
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
