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

test('Add source groups Drive, SharePoint and Confluence by provider and opens the chosen connection form', async ({
  page,
}) => {
  let nativeDrive = true
  let nativeSharePoint = true
  let nativeConfluence = true
  let documentTypes = ['google_drive_documents', 'sharepoint_documents', 'confluence']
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
        confluence_service_available: nativeConfluence,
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
  const confluence = /^Confluence Cloud\b/
  const driveSetup = 'Connect a Google Drive folder'
  const sharePointSetup = 'Connect SharePoint'
  const confluenceSetup = 'Connect a Confluence space'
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
  await expect(source.getByRole('radio', { name: confluence })).toHaveCount(1)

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
    {
      provider: confluence,
      reader: /^Use each reader['’]s Atlassian account/,
      field: 'Space IDs',
      native: /^Use a service account/,
      setup: confluenceSetup,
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
  nativeConfluence = false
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
  await expect(source.getByRole('radio', { name: confluence })).toHaveCount(0)
  await source.getByRole('radio', { name: drive }).click()
  await next.click()
  await expect(page.getByRole('dialog', { name: driveSetup })).toBeVisible()
  expect(sourcesDocumentLoads).toBe(documentLoadsBeforeCapabilityChanges)

  nativeSharePoint = true
  nativeConfluence = true
  for (const [search, setup] of [
    ['drive=new', driveSetup],
    ['add=google_drive', driveSetup],
    ['sharepoint=new', sharePointSetup],
    ['add=sharepoint', sharePointSetup],
    ['confluence=new', confluenceSetup],
    ['add=confluence_service', confluenceSetup],
  ]) {
    await page.goto(`${PATH}?${search}`)
    await expect(page.getByRole('dialog', { name: setup })).toBeVisible()
    await expect(picker).toBeHidden()
  }
  expect(writes).toEqual([])
})

test('Confluence setup retries a rejected token without duplicating its source or Collection', async ({
  page,
}) => {
  const overview = '/api/admin/data-sources/overview'
  const connections = '/api/admin/source-connections'
  const collection = {
    id: 'test-collection',
    name: 'Team pages',
    slug: 'team-pages',
    visibility: 'private',
  }
  const connection = { id: 'test-source' }
  const writes: string[] = []
  let tokens = 0
  let synced = false
  await page.route(`**${overview}`, (route) =>
    route.fulfill({
      json: {
        can_store_secrets: true,
        confluence_service_available: true,
        admin_uploads_shared: false,
        sources: [],
      },
    }),
  )
  await page.route('**/api/collections', async (route) => {
    if (route.request().method() !== 'POST') {
      const viewer = JSON.parse((await page.locator('#agnes-bootstrap').textContent()) ?? '{}').user
      return route.fulfill({
        json: {
          items: [
            { id: 'own', name: 'My empty Collection', slug: 'own', created_by: viewer.id },
            { id: 'other', name: 'Another admin’s Collection', slug: 'other', created_by: 'other' },
          ],
        },
      })
    }
    writes.push('collection')
    expect(route.request().postDataJSON()).toEqual({ name: collection.name })
    await route.fulfill({ status: 201, json: collection })
  })
  await page.route(`**${connections}`, async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    writes.push('source')
    expect(route.request().postDataJSON()).toMatchObject({
      source_type: 'confluence_service',
      config: {
        site_url: 'https://example.atlassian.net',
        cloud_id: '12345678-abcd-1234-abcd-12345678abcd',
        space_id: '42',
        service_account_email: 'service@example.com',
        collection_id: collection.id,
        schedule: 'every 6h',
      },
    })
    await route.fulfill({ status: 201, json: connection })
  })
  await page.route(`**${connections}/${connection.id}`, async (route) => {
    if (route.request().method() !== 'PUT')
      return route.fulfill({
        json: synced
          ? {
              ...connection,
              config: {
                sync: {
                  last_job_id: 'test-job',
                  last_result: { added: 2, updated: 0, unchanged: 0, deleted: 0, failed_count: 0 },
                },
              },
            }
          : connection,
      })
    writes.push('update')
    await route.fulfill({ json: connection })
  })
  await page.route(`**${connections}/${connection.id}/secret`, async (route) => {
    writes.push('token')
    expect(route.request().postDataJSON().kind).toBe('storage')
    tokens++
    if (tokens === 1) {
      await route.fulfill({
        status: 400,
        json: { detail: 'confluence_service_token_rejected: This account cannot read the space.' },
      })
    } else {
      await route.fulfill({ status: 204 })
    }
  })
  await page.route(`**${connections}/${connection.id}/test`, async (route) => {
    writes.push('test')
    await route.fulfill({ json: { ok: true } })
  })
  await page.route('**/api/jobs/test-job', (route) =>
    route.fulfill({
      json: { job: { id: 'test-job', status: 'done', finished_at: '2026-01-01T12:00:00Z' } },
    }),
  )
  await page.route('**/api/jobs', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    writes.push('sync')
    expect(route.request().postDataJSON()).toMatchObject({
      kind: 'document-source-sync',
      payload: { connection_id: connection.id },
    })
    synced = true
    await route.fulfill({ json: { job: { id: 'test-job' } } })
  })

  await gotoSettled(page, `${PATH}?confluence=new`, entry)
  const panel = page.getByRole('dialog', { name: 'Connect a Confluence space' })
  await panel.getByLabel('Connection name').fill('Team Confluence')
  await panel.getByLabel('Confluence site URL').fill('https://Example.atlassian.net')
  await panel.getByLabel('Atlassian Cloud ID').fill('12345678-abcd-1234-abcd-12345678abcd')
  await panel.getByLabel('Space ID').fill('42')
  await panel.getByLabel('Service account email').fill('service@example.com')
  await panel.getByLabel('Scoped API token').fill('unused-token')
  await panel.getByRole('button', { name: 'Continue' }).click()
  await panel.getByRole('combobox', { name: 'Collection' }).click()
  await expect(page.getByRole('option', { name: 'My empty Collection' })).toBeVisible()
  await expect(page.getByRole('option', { name: 'Another admin’s Collection' })).toHaveCount(0)
  await page.getByRole('option', { name: 'Create a private Collection…' }).click()
  await panel.getByLabel('New Collection name').fill(collection.name)
  const save = panel.getByRole('button', { name: 'Save, test & sync' })
  await save.click()
  await expect(panel.getByText('This account cannot read the space.')).toBeVisible()
  await expect(panel.getByLabel('New Collection name')).toBeHidden()
  expect(writes).toEqual(['collection', 'source', 'token'])
  await panel.getByRole('button', { name: 'Back' }).click()
  await panel.getByLabel('Scoped API token').fill('accepted-token')
  await panel.getByRole('button', { name: 'Continue' }).click()
  await save.click()
  await expect(panel.getByRole('link', { name: collection.name })).toBeVisible()
  await expect(panel.getByText(/2 added/)).toBeVisible()
  expect(writes).toEqual(['collection', 'source', 'token', 'update', 'token', 'test', 'sync'])
})
