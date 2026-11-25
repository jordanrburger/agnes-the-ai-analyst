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
