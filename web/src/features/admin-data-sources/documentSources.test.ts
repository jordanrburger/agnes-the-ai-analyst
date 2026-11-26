import { expect, it } from 'vitest'
import {
  confluenceDownloadHostsText,
  documentDraftDestinationOptions,
  documentDraftErrors,
  draftSettings,
  isDocumentSource,
  updateConfluenceDownloadHosts,
} from './documentSources'
import { sourceCardProps } from './model'

it('offers only collections that are not fed by a connected source for a new draft', () => {
  expect(
    documentDraftDestinationOptions([
      { id: 'new', name: 'New manuscripts', slug: 'new', source: null },
      {
        id: 'drive',
        name: 'Synced handbooks',
        slug: 'drive',
        source: { type: 'google_drive', connection_id: 'service-account' },
      },
      { id: 'plain', name: 'Plain collection', slug: 'plain' },
    ]),
  ).toEqual([
    { value: 'new', label: 'New manuscripts' },
    { value: 'plain', label: 'Plain collection' },
  ])
})

it('marks a saved choice as stale only after the destination list has loaded', () => {
  const draft = {
    name: 'Manuals',
    collection_id: 'documents',
    fields: { client_id: 'client1', root_id: 'folder1' },
  }
  expect(documentDraftErrors('google_drive_documents', draft)).toEqual({})
  expect(documentDraftErrors('google_drive_documents', draft, [{ value: 'documents' }])).toEqual({})
  expect(documentDraftErrors('google_drive_documents', draft, [{ value: 'new' }])).toEqual({
    collection_id: 'The selected collection is no longer available. Choose another collection.',
  })
})

it.each([
  { input: 'docling-cuda', saved: 'docling-cpu', valid: true },
  { input: 'docling-cpu', saved: 'docling-cpu', valid: true },
  { input: 'default', saved: undefined, valid: true },
  { input: 'unknown', saved: undefined, valid: false },
])('validates and serializes document preparation $input', ({ input, saved, valid }) => {
  const draft = {
    name: 'Docs',
    collection_id: 'collection1',
    fields: {
      client_id: 'client1',
      root_id: 'folder1',
      preparation_profile: input,
    },
  }

  expect(Object.keys(documentDraftErrors('google_drive_documents', draft))).toEqual(
    valid ? [] : ['preparation_profile'],
  )
  expect(draftSettings('google_drive_documents', draft).config.preparation_profile).toBe(saved)
})

it('keeps reader access distinct from a Drive service-account connection', () => {
  const managed = draftSettings('google_drive_documents', {
    name: 'Manuals',
    collection_id: 'documents',
    fields: { client_id: 'client1', root_id: 'folder1' },
  })
  const card = { id: 'drive1', name: managed.name, derived: false, is_default: false }
  expect(managed.source_type).toBe('google_drive_documents')
  expect(isDocumentSource(managed.source_type)).toBe(true)
  expect(isDocumentSource('google_drive')).toBe(false)
  expect(sourceCardProps({ ...card, source_type: managed.source_type }).kind).toBe(
    'Google Drive with reader access',
  )
  expect(
    sourceCardProps({
      ...card,
      source_type: 'google_drive',
      drive_sync: {
        folder_id: 'folder1',
        recursive: false,
        schedule: 'manual',
        deletion_refused: false,
      },
    }),
  ).toMatchObject({ kind: 'Google Drive', status: 'scheduled' })
})

it('saves a confirmed SharePoint folder with its delegated app and destination', () => {
  const draft = {
    name: 'SharePoint manuals',
    collection_id: 'documents',
    fields: {
      sharepoint_connection_id: 'sharepoint1',
      source_scope_id: 'folder1',
      site_host: ' EXAMPLE.sharepoint.com ',
      client_id: '7cfe6228-a7d1-4bc9-bc81-74d71acdcb38',
      preparation_profile: 'docling-cpu',
      schedule: 'every 2m',
    },
  }
  expect(documentDraftErrors('sharepoint_documents', draft)).toEqual({})
  expect(draftSettings('sharepoint_documents', draft)).toEqual({
    name: 'SharePoint manuals',
    source_type: 'sharepoint_documents',
    config: {
      collection_id: 'documents',
      ...draft.fields,
      site_host: 'example.sharepoint.com',
    },
  })
  expect(
    documentDraftErrors('sharepoint_documents', {
      ...draft,
      fields: {
        ...draft.fields,
        source_scope_id: '',
        site_host: 'https://example.sharepoint.com/sites/manuals',
        client_id: 'not-an-object-id',
      },
    }),
  ).toEqual({
    source_scope_id: 'Choose a confirmed folder.',
    site_host: 'Enter a host such as example.sharepoint.com.',
    client_id: 'Enter the application (client) ID as a GUID.',
  })
})

const confluenceDraft = {
  name: 'Confluence manuals',
  collection_id: 'documents',
  fields: { site_url: 'https://docs.atlassian.net', space_ids: '42, 43' },
}

it('saves a normalized optional Confluence attachment host list', () => {
  const draft = {
    ...confluenceDraft,
    fields: {
      ...confluenceDraft.fields,
      download_hosts: ' Media.Example.com, docs.cdn.example.com media.example.com, ',
    },
  }
  expect(documentDraftErrors('confluence', draft)).toEqual({})
  expect(draftSettings('confluence', draft).config.download_hosts).toEqual([
    'media.example.com',
    'docs.cdn.example.com',
  ])
  expect(draftSettings('confluence', confluenceDraft).config).not.toHaveProperty('download_hosts')
})

it.each([
  '*.example.com',
  'https://media.example.com/download',
  'media.example.com:443',
  '127.0.0.1',
  ',,',
  Array.from({ length: 51 }, (_, index) => `cdn${index}.example.com`).join(', '),
])('rejects an invalid Confluence attachment host list', (download_hosts) => {
  expect(
    documentDraftErrors('confluence', {
      ...confluenceDraft,
      fields: { ...confluenceDraft.fields, download_hosts },
    }),
  ).toHaveProperty('download_hosts')
})

it('rehydrates, updates, and clears Confluence hosts in a replacement config', () => {
  const config = {
    ...draftSettings('confluence', confluenceDraft).config,
    schedule: 'every 1h',
    preparation_profile: 'docling-cpu',
  }
  const saved = { ...config, download_hosts: ['media.example.com', 'docs.cdn.example.com'] }
  expect(confluenceDownloadHostsText(saved.download_hosts)).toBe(
    'media.example.com, docs.cdn.example.com',
  )
  expect(updateConfluenceDownloadHosts(saved, ['cdn.example.com'])).toEqual({
    ...config,
    download_hosts: ['cdn.example.com'],
  })
  expect(updateConfluenceDownloadHosts(saved, [])).toEqual(config)
})
