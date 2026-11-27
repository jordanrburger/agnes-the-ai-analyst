import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DocumentResults, sourceName } from './DocumentResults'
import type { FoundDocument } from './foundDocuments'

const doc = (over: Partial<FoundDocument>): FoundDocument => ({
  key: over.fileId ?? 'f1',
  fileId: 'f1',
  collectionId: 'col_1',
  name: 'MSA.pdf.md',
  url: null,
  snippet: 'renewal term is twenty four months',
  passage: '',
  nameOnly: false,
  partial: false,
  folder: '',
  collectionSlug: '',
  collection: '',
  modifiedAt: null,
  modifiedBy: null,
  page: null,
  ...over,
})

const rows = (documents: FoundDocument[]) => {
  render(<DocumentResults search={{ documents, outcome: null, searchedIn: null, tried: '' }} />)
  return screen.getAllByRole('listitem')
}

describe('document result row', () => {
  it('shows when and by whom the file last changed, then where it lives', () => {
    const [row] = rows([
      doc({
        modifiedAt: '2024-10-06T14:32:00+00:00',
        modifiedBy: 'Anna Fields',
        folder: 'Customers › Acme',
      }),
    ])
    const meta = row?.querySelector('.chat-things__meta')
    expect(meta?.textContent).toMatch(/^Changed .*2024 · by A\. Fields · Customers › Acme$/)
    expect(meta?.querySelector('time')?.getAttribute('title')).toMatch(/by Anna Fields$/)
    expect(meta?.querySelector('[title="Anna Fields"]')).not.toBeNull()
  })

  it('leaves no separator behind when a value is unknown', () => {
    const [onlyFolder, onlyAuthor, nothing] = rows([
      doc({ fileId: 'a', folder: 'Uploads' }),
      doc({ fileId: 'b', modifiedBy: 'SharePoint App' }),
      doc({ fileId: 'c' }),
    ])
    expect(onlyFolder?.querySelector('.chat-things__meta')?.textContent).toBe('Uploads')
    expect(onlyAuthor?.querySelector('.chat-things__meta')?.textContent).toBe('by SharePoint App')
    expect(nothing?.querySelector('.chat-things__meta')).toBeNull()
  })

  it('puts the page after the quote, only when the index knows it', () => {
    const [paged, unpaged] = rows([doc({ fileId: 'a', page: 4 }), doc({ fileId: 'b' })])
    expect(paged?.querySelector('.chat-things__snippet-end')?.textContent).toBe('p. 4')
    expect(unpaged?.querySelector('.chat-things__snippet-end')).toBeNull()
  })

  it('names a converted copy by its source file and type', () => {
    const [row] = rows([doc({})])
    expect(row?.textContent).toContain('MSA.pdf')
    expect(row?.textContent).not.toContain('.pdf.md')
    expect(row?.querySelector('.chat-things__kind')?.textContent).toBe('PDF')
    expect(sourceName('notes.md')).toBe('notes.md')
  })
})
