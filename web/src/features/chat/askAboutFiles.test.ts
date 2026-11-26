import { describe, expect, it, vi } from 'vitest'

const askInChat = vi.fn((..._args: unknown[]) => Promise.resolve(true))
vi.mock('../../patterns/askHandoff', () => ({ askInChat }))

const { askAboutFilesInChat } = await import('./foundDocuments')

const doc = (name: string, folder = '') => ({
  key: `${folder}/${name}`,
  fileId: `cf_${name}`,
  name,
  url: null,
  snippet: '',
  nameOnly: false,
  folder,
  collectionSlug: 'contracts',
  collection: 'Contracts',
})

describe('asking about chosen files', () => {
  it('hands every chosen file to the chat, keeping each name even under a very deep folder', async () => {
    const deep = 'Clients/Region/Year/Quarter/Department/Project/Archive/'.repeat(8)
    await askAboutFilesInChat([doc('a.docx'), doc('Signed SOW.pdf', deep)])
    const about = askInChat.mock.calls[0]?.[2] as { kind: string; files: string[] }
    expect(about.kind).toBe('documents')
    expect(about.files).toHaveLength(2)
    expect(about.files[0]).toContain('a.docx')
    expect(about.files[1]).toContain('Signed SOW.pdf')
    for (const file of about.files) expect(file.length).toBeLessThanOrEqual(300)
  })
})
