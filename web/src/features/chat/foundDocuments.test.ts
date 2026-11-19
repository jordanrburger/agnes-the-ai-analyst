import { describe, expect, it } from 'vitest'
import { documentLinks, documentsOf } from './foundDocuments'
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

  it('ignores other tools and failed searches', () => {
    expect(documentsOf({ ...search([{ filename: 'a' }]), tool: 'mcp__agnes__query' })).toEqual([])
    expect(documentsOf({ ...search([{ filename: 'a' }]), state: 'output-error' })).toEqual([])
  })
})
