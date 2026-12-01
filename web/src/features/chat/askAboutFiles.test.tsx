import { describe, expect, it } from 'vitest'
import { ASK_HANDOFF_KEY } from '../../patterns/askHandoff'
import { askAboutFilesInChat } from './foundDocuments'

const doc = (name: string, folder = '') => ({
  key: `${folder}/${name}`,
  fileId: `cf_${name}`,
  name,
  title: name,
  url: null,
  snippet: '',
  nameOnly: false,
  partial: false,
  modifiedAt: null,
  modifiedBy: null,
  page: null,
  terms: [],
  folder,
  collectionSlug: 'contracts',
  collection: 'Contracts',
  collectionId: 'col_1',
  passage: '',
})

describe('asking about chosen files', () => {
  it('hands every chosen file to the chat, keeping each name even under a very deep folder', async () => {
    const deep = 'Clients/Region/Year/Quarter/Department/Project/Archive/'.repeat(8)
    await askAboutFilesInChat([doc('a.docx'), doc('Signed SOW.pdf', deep)])
    const handoff = JSON.parse(sessionStorage.getItem(ASK_HANDOFF_KEY) ?? '{}') as {
      about?: { kind: string; files: string[] }
    }
    expect(handoff.about?.kind).toBe('documents')
    expect(handoff.about?.files).toHaveLength(2)
    expect(handoff.about?.files[0]).toContain('a.docx')
    expect(handoff.about?.files[1]).toContain('Signed SOW.pdf')
    for (const file of handoff.about?.files ?? []) expect(file.length).toBeLessThanOrEqual(300)
  })
})
