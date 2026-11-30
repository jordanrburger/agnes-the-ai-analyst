import { describe, expect, it } from 'vitest'
import {
  compactFolders,
  documentLinks,
  documentsOf,
  matchedParts,
  searchTerms,
} from './foundDocuments'
import type { ToolPart } from './model'

const search = (results: unknown[]): ToolPart =>
  ({
    type: 'tool',
    tool_use_id: 'd1',
    tool: 'mcp__agnes__collections_search',
    args: { query: 'sow' },
    state: 'output-available',
    result: { results },
  }) as ToolPart

describe('found documents', () => {
  it('lists each file once with its link and passage, name-only matches last', () => {
    const documents = documentsOf(
      search([
        { file_id: 'f9', filename: 'rates.xlsx', matched_on: 'filename', confidence: 'low' },
        {
          file_id: 'f1',
          filename: 'Acme SOW.docx',
          source_url: 'https://x.test/a',
          text: 'scope  covers',
        },
        { file_id: 'f1', filename: 'Acme SOW.docx', source_url: 'https://x.test/a', text: 'fees' },
        { file_id: 'f2', filename: 'Notes.pdf', source_url: 'javascript:alert(1)', text: 'n' },
      ]),
    )
    expect(documents.map((d) => [d.name, d.url, d.snippet, d.nameOnly])).toEqual([
      ['Acme SOW.docx', 'https://x.test/a', 'scope covers', false],
      ['Notes.pdf', null, 'n', false],
      ['rates.xlsx', null, '', true],
    ])
    expect(documentLinks(documents)).toBe('- [Acme SOW.docx](https://x.test/a)')
  })

  it('quotes and points the preview at the sentence that matched, not the chunk start', () => {
    const [document] = documentsOf({
      ...search([
        {
          file_id: 'f1',
          corpus_id: 'col_1',
          filename: 'SOW.md',
          text: 'Section 38 covers interviews.\n\n## Fees\n\nThe renewal fee is 40 000 EUR per year. Travel is extra.',
        },
      ]),
      args: { query: 'what is the renewal fee' },
    })
    expect(document?.collectionId).toBe('col_1')
    expect(document?.snippet.startsWith('The renewal fee is 40 000 EUR')).toBe(true)
    expect(document?.passage).toContain('The renewal fee is 40 000 EUR per year.')
    expect(document?.passage).not.toContain('Section 38')
  })

  it('lengthens a short passage with the text exactly as the document has it', () => {
    const [document] = documentsOf({
      ...search([
        {
          file_id: 'f1',
          corpus_id: 'col_1',
          filename: 'SOW.md',
          text: 'The renewal fee is EUR 40.000 per year. Travel is extra.',
        },
      ]),
      args: { query: 'renewal fee' },
    })
    expect(document?.passage).toBe('The renewal fee is EUR 40.000 per year. Travel is extra.')
  })

  it('keeps the start of the passage when no search word is in it', () => {
    const [document] = documentsOf(
      search([{ file_id: 'f1', corpus_id: 'c', filename: 'a.md', text: 'Plain text here.' }]),
    )
    expect(document?.snippet).toBe('Plain text here.')
    expect(document?.passage).toBe('Plain text here.')
  })

  it('puts a file holding every search word before files holding only some', () => {
    const documents = documentsOf({
      ...search([
        { file_id: 'f2', filename: 'rates.xlsx', text: 'Diligence rate card by role.' },
        { file_id: 'f1', filename: 'SOW.docx', text: 'Notes only.' },
        { file_id: 'f1', filename: 'SOW.docx', text: 'Technology diligence scope.' },
      ]),
      args: { query: 'technology diligence' },
    })
    expect(documents.map((d) => [d.name, d.partial, d.snippet])).toEqual([
      ['SOW.docx', false, 'Technology diligence scope.'],
      ['rates.xlsx', true, 'Diligence rate card by role.'],
    ])
  })

  it('counts words in the file name, folder or collection, and trusts cut-short passages', () => {
    const documents = documentsOf({
      ...search([
        {
          file_id: 'f1',
          filename: 'Fees.docx',
          path: 'Acme/Fees.docx',
          text: 'Renewal is yearly.',
        },
        { file_id: 'f2', filename: 'Notes.md', text: 'Renewal terms…', truncated: true },
        { file_id: 'f3', filename: 'Other.md', text: 'Renewal of badges.' },
      ]),
      args: { query: 'acme renewal fees' },
    })
    expect(documents.map((d) => [d.name, d.partial])).toEqual([
      ['Fees.docx', false],
      ['Notes.md', false],
      ['Other.md', true],
    ])
  })

  it('needs every search word as a whole word, short ones included', () => {
    const documents = documentsOf({
      ...search([
        { file_id: 'f1', filename: 'a.md', text: 'The Q1 budget for the implant line.' },
        { file_id: 'f2', filename: 'b.md', text: 'The Q4 budget for the plant.' },
      ]),
      args: { query: 'Q4 budget of plant' },
    })
    expect(documents.map((d) => [d.name, d.partial])).toEqual([
      ['b.md', false],
      ['a.md', true],
    ])
  })

  it('ignores possessive endings but keeps a quoted letter when judging full matches', () => {
    const owner = documentsOf({
      ...search([{ file_id: 'f1', filename: 'a.md', text: 'Customer account setup.' }]),
      args: { query: 'customer’s account' },
    })
    expect(owner.map((d) => d.partial)).toEqual([false])
    const shares = documentsOf({
      ...search([
        { file_id: 'f1', filename: 'a.md', text: 'Class S shares vest.' },
        { file_id: 'f2', filename: 'b.md', text: 'Class A shares vest.' },
      ]),
      args: { query: "Class 'S' shares" },
    })
    expect(shares.map((d) => [d.name, d.partial])).toEqual([
      ['a.md', false],
      ['b.md', true],
    ])
  })

  it('requires exactly the words search uses, whatever their case', () => {
    const partial = (query: string, text: string) =>
      documentsOf({ ...search([{ file_id: 'f1', filename: 'a.md', text }]), args: { query } })[0]
        ?.partial
    expect(partial('sales BY region', 'Region: Europe. Sales grew.')).toBe(false)
    expect(partial('CEO AND CFO salaries', 'CEO/CFO salaries for Q4.')).toBe(false)
    expect(partial('Q4’s revenue', 'Q4 revenue grew.')).toBe(false)
    expect(partial('İstanbul budget', 'The İstanbul budget.')).toBe(false)
  })

  it('drops filler words from the search terms', () => {
    expect(searchTerms('What is the renewal fee for Acme?')).toEqual(['renewal', 'fee', 'acme'])
  })

  it('ignores other tools and failed searches', () => {
    expect(documentsOf({ ...search([{ filename: 'a' }]), tool: 'mcp__agnes__query' })).toEqual([])
    expect(documentsOf({ ...search([{ filename: 'a' }]), state: 'output-error' })).toEqual([])
  })

  it('keeps when and by whom the source changed the file, and the page of the quoted passage', () => {
    const [changed, upload, byName] = documentsOf(
      search([
        {
          file_id: 'f1',
          filename: 'MSA.pdf.md',
          text: 'sow renewal',
          modified_at: '2026-10-06T14:32:00+00:00',
          modified_by: 'Anna Fields',
          page: 4,
        },
        { file_id: 'f2', filename: 'Notes.md', text: 'sow', modified_at: null, page: 0 },
        { file_id: 'f3', filename: 'sow.xlsx', matched_on: 'filename', page: 2 },
      ]),
    )
    expect([changed?.modifiedAt, changed?.modifiedBy, changed?.page]).toEqual([
      '2026-10-06T14:32:00+00:00',
      'Anna Fields',
      4,
    ])
    expect([upload?.modifiedAt, upload?.modifiedBy, upload?.page]).toEqual([null, null, null])
    expect(byName?.page).toBeNull()
  })

  it('names a converted copy by its source file and keeps the folder clean', () => {
    const [synced, older, upload, versioned, versionedUpload] = documentsOf(
      search([
        { file_id: 'a', filename: 'Offer.md', path: 'Sales/Acme/Offer.pdf', text: 'sow' },
        { file_id: 'b', filename: 'Deck.pptx.md', path: 'Sales/Deck.pptx.md', text: 'sow' },
        { file_id: 'c', filename: 'notes.md', path: 'Team/notes.md', text: 'sow' },
        { file_id: 'd', filename: 'Offer.v2.md', path: 'Sales/Offer.v2.pdf', text: 'sow' },
        { file_id: 'e', filename: 'Notes.v2.md', path: 'Team/Notes.v2.md', text: 'sow' },
      ]),
    )
    expect([synced?.title, synced?.name, synced?.folder]).toEqual([
      'Offer.pdf',
      'Offer.md',
      'Sales › Acme',
    ])
    expect([older?.title, older?.folder]).toEqual(['Deck.pptx', 'Sales'])
    expect([upload?.title, upload?.folder]).toEqual(['notes.md', 'Team'])
    expect([versioned?.title, versioned?.folder]).toEqual(['Offer.v2.pdf', 'Sales'])
    expect([versionedUpload?.title, versionedUpload?.folder]).toEqual(['Notes.v2.md', 'Team'])
  })

  it('drops the page when a page break sits between the chunk start and the quote', () => {
    const [first, later] = documentsOf(
      search([
        { file_id: 'a', filename: 'A.md', text: 'The sow is signed. More text.', page: 3 },
        {
          file_id: 'b',
          filename: 'B.md',
          text: 'Intro text here.\n\n---\n\nThe sow is signed.',
          page: 3,
        },
      ]),
    )
    expect(first?.page).toBe(3)
    expect(later?.page).toBeNull()
  })

  it('marks the searched words, whole words and their endings, never inside another word', () => {
    const marked = (text: string, query: string) =>
      matchedParts(text, searchTerms(query))
        .filter((part) => part.match)
        .map((part) => part.text)
    expect(marked('Renewals renew. The renewal fee', 'renewal fee')).toEqual([
      'Renewals',
      'renewal',
      'fee',
    ])
    expect(marked('prerenewal (renewal)', 'renewal')).toEqual(['renewal'])
    expect(marked('a+b (c)', 'a+b')).toEqual([])
    expect(matchedParts('plain', [])).toEqual([{ text: 'plain', match: false }])
  })

  it('drops the folder levels every result in a collection shares, keeping two', () => {
    const [acme, north, alone] = documentsOf(
      search([
        {
          file_id: 'a',
          corpus_id: 'c1',
          filename: 'a.md',
          path: 'Customers/Acme/Sales/a.md',
          text: 'sow',
        },
        {
          file_id: 'b',
          corpus_id: 'c1',
          filename: 'b.md',
          path: 'Customers/North/Legal/b.md',
          text: 'sow',
        },
        { file_id: 'c', corpus_id: 'c2', filename: 'c.md', path: 'Team/Notes/c.md', text: 'sow' },
      ]),
    )
    const folders = compactFolders([acme, north, alone].filter((d) => d !== undefined))
    expect(folders.get('a')).toBe('Acme › Sales')
    expect(folders.get('b')).toBe('North › Legal')
    expect(folders.get('c')).toBe('Team › Notes')
  })

  it('marks the plural of a searched word but not a longer different word', () => {
    const marked = (text: string, query: string) =>
      matchedParts(text, searchTerms(query))
        .filter((part) => part.match)
        .map((part) => part.text)
    expect(marked('art articles artificial arts', 'art')).toEqual(['art', 'arts'])
    const [decomposed] = documentsOf({
      ...search([{ file_id: 'a', filename: 'A.md', text: 'Zpráva za c\u030ctvrtletí.' }]),
      args: { query: 'čtvrtletí' },
    })
    expect(marked(decomposed?.snippet ?? '', 'čtvrtletí')).toEqual(['čtvrtletí'])
  })

  it('opens the quote with … unless it starts a real sentence, and moves to a late match', () => {
    const [mid, real, late, far] = documentsOf({
      ...search([
        { file_id: 'a', filename: 'A.md', text: 'Revenue grew 3.5 million after the renewal.' },
        { file_id: 'b', filename: 'B.md', text: 'Intro line. The renewal is due.' },
        {
          file_id: 'c',
          filename: 'C.md',
          text: `${'Long preamble words '.repeat(6)}and then the renewal clause applies.`,
        },
        {
          file_id: 'd',
          filename: 'D.md',
          text: `${'Long preamble words '.repeat(20)}and then the renewal clause applies.`,
        },
      ]),
      args: { query: 'renewal' },
    })
    expect(far?.passage).toContain('renewal clause applies.')
    expect(mid?.snippet.startsWith('…')).toBe(true)
    expect(real?.snippet).toBe('The renewal is due.')
    expect(late?.snippet.startsWith('…')).toBe(true)
    expect(late?.snippet.indexOf('renewal')).toBeLessThan(60)
  })
})
