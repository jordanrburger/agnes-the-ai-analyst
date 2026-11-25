import { expect, it } from 'vitest'
import { documentDraftErrors, draftSettings } from './documentSources'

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

  expect(Object.keys(documentDraftErrors('google_drive', draft))).toEqual(
    valid ? [] : ['preparation_profile'],
  )
  expect(draftSettings('google_drive', draft).config.preparation_profile).toBe(saved)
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
