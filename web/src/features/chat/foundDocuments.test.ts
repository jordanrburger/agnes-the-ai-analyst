import { describe, expect, it } from 'vitest'
import { documentLinks, documentsOf, searchTerms } from './foundDocuments'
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
    expect(document?.snippet.startsWith('…The renewal fee is 40 000 EUR')).toBe(true)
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

  it('keeps acronyms but not joiners, and drops possessives after digits', () => {
    const partial = (query: string, text: string) =>
      documentsOf({ ...search([{ file_id: 'f1', filename: 'a.md', text }]), args: { query } })[0]
        ?.partial
    expect(partial('CAN bus', 'School bus maintenance.')).toBe(true)
    expect(partial('can I find the bus', 'School bus maintenance.')).toBe(false)
    expect(partial('CEO AND CFO salaries', 'CEO/CFO salaries for Q4.')).toBe(false)
    expect(partial('Q4’s revenue', 'Q4 revenue grew.')).toBe(false)
  })

  it('drops filler words from the search terms', () => {
    expect(searchTerms('What is the renewal fee for Acme?')).toEqual(['renewal', 'fee', 'acme'])
  })

  it('ignores other tools and failed searches', () => {
    expect(documentsOf({ ...search([{ filename: 'a' }]), tool: 'mcp__agnes__query' })).toEqual([])
    expect(documentsOf({ ...search([{ filename: 'a' }]), state: 'output-error' })).toEqual([])
  })
})
