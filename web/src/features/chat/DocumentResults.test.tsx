import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DocumentResults } from './DocumentResults'
import type { FoundDocument } from './foundDocuments'

const doc = (over: Partial<FoundDocument>): FoundDocument => ({
  key: over.fileId ?? 'f1',
  fileId: 'f1',
  collectionId: 'col_1',
  name: 'MSA.md',
  title: 'MSA.pdf',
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
  terms: [],
  ...over,
})

const rows = (documents: FoundDocument[]) => {
  render(<DocumentResults search={{ documents, outcome: null, searchedIn: null, tried: '' }} />)
  return screen.getAllByRole('listitem')
}

describe('document result row', () => {
  it('quotes first, then the page, when and by whom it changed, and where it lives', () => {
    const [row] = rows([
      doc({
        modifiedAt: '2024-10-06T14:32:00+00:00',
        modifiedBy: 'Anna Fields',
        folder: 'Customers › Acme',
        page: 4,
      }),
    ])
    const body = row?.querySelector('.chat-things__body')
    const order = [...(body?.children ?? [])].map((el) => el.className)
    expect(order).toEqual(['chat-things__name', 'chat-things__snippet', 'chat-things__meta'])
    const meta = row?.querySelector('.chat-things__meta')
    expect(meta?.textContent).toMatch(
      /^p\. 4page 4 · Customers › Acme · Changed .*2024 by Anna Fields$/,
    )
    expect(meta?.querySelector('time')?.getAttribute('dateTime')).toBeTruthy()
  })

  it('leaves no separator or dangling word behind when a value is unknown', () => {
    const [onlyFolder, onlyAuthor, onlyDate, nothing] = rows([
      doc({ fileId: 'a', folder: 'Uploads' }),
      doc({ fileId: 'b', modifiedBy: 'Petr Novák' }),
      doc({ fileId: 'c', modifiedAt: '2024-10-06T14:32:00+00:00' }),
      doc({ fileId: 'd' }),
    ])
    expect(onlyFolder?.querySelector('.chat-things__meta')?.textContent).toBe('Uploads')
    expect(onlyAuthor?.querySelector('.chat-things__meta')?.textContent).toBe(
      'Changed by Petr Novák',
    )
    expect(onlyDate?.querySelector('.chat-things__meta')?.textContent).toMatch(/^Changed \S.*2024$/)
    expect(nothing?.querySelector('.chat-things__meta')).toBeNull()
  })

  it('names the file by its source name and type, and says slide for a deck', () => {
    const [pdf, deck] = rows([
      doc({ fileId: 'a' }),
      doc({ fileId: 'b', name: 'Deck.md', title: 'Deck.pptx', page: 7 }),
    ])
    expect(pdf?.textContent).toContain('MSA.pdf')
    expect(pdf?.querySelector('.chat-things__kind')?.textContent).toBe('PDF')
    expect(deck?.querySelector('.chat-things__meta')?.textContent).toMatch(/^slide 7slide 7$/)
  })
})
