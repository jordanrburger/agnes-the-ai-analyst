import { describe, expect, it } from 'vitest'
import type { ToolPart } from './model'
import { documentSearchOf, searchedInText, withDocumentSearch } from './documentSearch'
import { searchOutcomeCopy, searchOutcomeOf } from './searchOutcome'

const part = (over: Partial<ToolPart>): ToolPart =>
  ({
    type: 'tool',
    tool_use_id: 'p1',
    tool: 'mcp__agnes__collections_search',
    args: { query: 'sow' },
    state: 'output-available',
    result: { results: [] },
    ...over,
  }) as ToolPart

const empty = (extra: Record<string, unknown>, id = 'p1') =>
  part({ tool_use_id: id, result: { results: [], ...extra } as ToolPart['result'] })

describe('document search outcome', () => {
  it('says the search failed instead of nothing found', () => {
    const failed = part({
      state: 'output-error',
      result: '503 Service Unavailable — Search unavailable. (search_unavailable)',
    })
    const refused = part({ tool_use_id: 'r', state: 'output-error', result: '403 Forbidden' })
    const slow = part({ tool_use_id: 's', state: 'output-error', result: 'timeout' })
    expect(searchOutcomeOf([refused, slow])).toEqual({ kind: 'failed', retry: true })
    expect(searchOutcomeOf([slow, refused])).toEqual({ kind: 'failed', retry: true })
    expect(searchOutcomeOf([failed])).toEqual({ kind: 'failed', retry: true })
    expect(
      searchOutcomeOf([part({ state: 'output-error', result: '403 Forbidden — not allowed' })]),
    ).toEqual({ kind: 'failed', retry: false })
    expect(
      searchOutcomeOf([
        part({
          state: 'output-error',
          result: 'Error executing tool collections_search: 403: Forbidden',
        }),
      ]),
    ).toEqual({ kind: 'failed', retry: false })
  })

  it('tells a capped search from a failed one and ignores a too-generic query', () => {
    const capped = part({
      state: 'output-error',
      result: '422 — Search query too broad. (search_query_too_broad) reason: capped_no_match',
    })
    expect(searchOutcomeOf([capped])).toEqual({ kind: 'partial' })
    expect(searchOutcomeOf([empty({ truncated: true, candidates_capped: true })])).toEqual({
      kind: 'partial',
    })
    expect(
      searchOutcomeOf([
        empty({ truncated: true, candidates_capped: true, truncated_source: 'filename' }),
      ]),
    ).toEqual({ kind: 'no_match', collections: 0 })
    const generic = part({ state: 'output-error', result: '422 — reason: no_usable_term' })
    expect(searchOutcomeOf([generic])).toBeNull()
  })

  it('separates no match, still indexing and no access', () => {
    expect(searchOutcomeOf([empty({ searched_collections: 3 })])).toEqual({
      kind: 'no_match',
      collections: 3,
    })
    expect(searchOutcomeOf([empty({ searched_collections: 2, still_indexing: 4 })])).toEqual({
      kind: 'syncing',
      collections: 2,
      syncing: 4,
      names: [],
    })
    expect(
      searchOutcomeCopy({ kind: 'syncing', collections: 2, syncing: 1, names: ['Deals 2026'] })
        .body,
    ).toContain('Deals 2026')
    expect(searchOutcomeOf([empty({ searched_collections: 0 })])).toEqual({ kind: 'no_access' })
  })

  it('shows nothing once any search in the turn found documents', () => {
    const found = part({
      tool_use_id: 'p2',
      result: { results: [{ file_id: 'f1', filename: 'Acme SOW.docx' }] },
    })
    expect(searchOutcomeOf([empty({ searched_collections: 3 }), found])).toBeNull()
  })

  it('trusts a search that ran over one that failed, and reports failure only when none ran', () => {
    const failed = part({ tool_use_id: 'p2', state: 'output-error', result: 'timeout' })
    expect(searchOutcomeOf([failed, empty({ searched_collections: 3 })])).toEqual({
      kind: 'no_match',
      collections: 3,
    })
    expect(searchOutcomeOf([failed])).toEqual({ kind: 'failed', retry: true })
  })

  it('stays quiet when company knowledge already found document passages', () => {
    const knowledge = part({
      tool_use_id: 'k1',
      tool: 'mcp__agnes__knowledge_search',
      result: { results: [{ type: 'chunk', filename: 'Acme SOW.docx' }] },
    })
    expect(searchOutcomeOf([knowledge, empty({ searched_collections: 3 })])).toBeNull()
  })

  it('does not call a wrong collection id a lack of access', () => {
    const scoped = part({
      args: { query: 'sow', collection_id: 'col_x' },
      result: { results: [], searched_collections: 0 },
    })
    expect(searchOutcomeOf([scoped])).toBeNull()
  })

  it('never shows a state for a stopped search or other tools', () => {
    expect(searchOutcomeOf([part({ stopped: true, state: 'output-error' })])).toBeNull()
    expect(searchOutcomeOf([part({ tool: 'mcp__agnes__query' })])).toBeNull()
  })
})

describe('document search block', () => {
  const found = (id: string, names: string[], count = names.length) =>
    part({
      tool_use_id: id,
      result: {
        results: [{ file_id: `f-${id}`, filename: `${id}.docx`, path: `Deals/Acme/${id}.docx` }],
        searched_in: { count, names, path_prefix: null },
      },
    })

  it('merges files from several searches into one block with their folder', () => {
    const search = documentSearchOf([found('a', ['Deals']), found('b', ['Deals'])], true)
    expect(search?.documents.map((d) => [d.name, d.folder])).toEqual([
      ['a.docx', 'Deals › Acme'],
      ['b.docx', 'Deals › Acme'],
    ])
    expect(search?.outcome).toBeNull()
  })

  it('names every collection the searches covered, not only the last one', () => {
    const search = documentSearchOf([found('a', ['Deals']), found('b', ['Finance'])], true)
    expect(search?.searchedIn).toEqual({ count: 2, names: ['Deals', 'Finance'], folders: [] })
  })

  it('strips untrusted-content fences from names and folders', () => {
    const fenced = (text: string) =>
      `<<<UNTRUSTED_ARTIFACT_CONTENT ab12>>>\n${text}\n<<<END_UNTRUSTED_ARTIFACT_CONTENT ab12>>>`
    const search = documentSearchOf(
      [
        part({
          result: {
            results: [
              { file_id: 'f1', filename: fenced('SOW.docx'), path: fenced('Deals/Acme/SOW.docx') },
            ],
          },
        }),
      ],
      true,
    )
    expect(search?.documents.map((d) => [d.name, d.folder])).toEqual([['SOW.docx', 'Deals › Acme']])
  })

  it('names where it looked, shortening long lists', () => {
    const both = searchedInText({ count: 2, names: ['Deals', 'Finance'], folders: [] })
    expect(both).toContain('Deals')
    expect(both).toContain('Finance')
    const many = searchedInText({ count: 7, names: ['A', 'B', 'C', 'D', 'E'], folders: [] })
    expect(many).not.toContain('C')
    expect(many).toContain('5')
    expect(searchedInText({ count: 1, names: ['Deals'], folders: ['Deals/Acme/'] })).toContain(
      'Acme',
    )
  })

  it('keeps every folder when searches looked in different ones', () => {
    const scoped = (folder: string, id: string) =>
      part({
        tool_use_id: id,
        result: {
          results: [{ file_id: `f_${id}`, filename: `${id}.pdf` }],
          searched_in: { count: 1, names: ['Deals'], path_prefix: folder },
        } as ToolPart['result'],
      })
    const search = documentSearchOf(
      [scoped('Deals/Acme/', 'p1'), scoped('Deals/Beta/', 'p2')],
      true,
    )
    expect(search?.searchedIn?.folders).toEqual(['Deals/Acme/', 'Deals/Beta/'])
  })

  it('says which folder a failed search tried', () => {
    const failed = part({
      args: { query: 'sow', path_prefix: 'Deals/Acme/' },
      state: 'output-error',
      result: 'timeout',
    })
    expect(documentSearchOf([failed], true)?.tried).toBe('Deals/Acme/')
  })

  it('shows the status only once the answer is finished', () => {
    const failed = part({ state: 'output-error', result: 'timeout' })
    expect(documentSearchOf([failed], false)).toBeNull()
    expect(documentSearchOf([failed], true)?.outcome).toEqual({ kind: 'failed', retry: true })
  })

  it('keeps the passage when a later search finds text in a file first matched by name', () => {
    const hit = (matched_on: string, text: string, id: string) =>
      part({
        tool_use_id: id,
        result: {
          results: [{ file_id: 'cf_1', filename: 'SOW.pdf', matched_on, text }],
        } as ToolPart['result'],
      })
    const search = documentSearchOf(
      [hit('filename', '', 'p1'), hit('content', 'Fee is 40k', 'p2')],
      true,
    )
    expect(search?.documents).toHaveLength(1)
    expect(search?.documents[0]?.nameOnly).toBe(false)
    expect(search?.documents[0]?.snippet).toContain('40k')
  })

  it('places one block in the first segment that searched documents', () => {
    const extras = withDocumentSearch(
      new Map(),
      [
        { key: 's1', parts: [part({ tool: 'mcp__agnes__crm_search_accounts' })] },
        { key: 's2', parts: [found('a', ['Deals'])] },
        { key: 's3', parts: [found('b', ['Deals'])] },
      ],
      true,
    )
    expect([...extras.keys()]).toEqual(['s2'])
    expect(extras.get('s2')?.map((extra) => extra.kind)).toEqual(['documents'])
  })
})

describe('ask about chosen files', () => {
  it('names the chosen files without internal ids', async () => {
    const { askAboutFilesLead, chosenFilesContext } = await import('./foundDocuments')
    const doc = (name: string) => ({
      key: name,
      fileId: `cf_${name}`,
      name,
      url: null,
      snippet: '',
      nameOnly: false,
      folder: '',
      collectionSlug: '',
      collection: '',
    })
    expect(chosenFilesContext([doc('a.docx'), doc('b.pdf')])).toEqual({
      title: '2 chosen files',
      state: 'a.docx · b.pdf',
    })
    expect(chosenFilesContext([doc('a.docx')]).title).toBe('a.docx')
    const filed = (folder: string) => ({ ...doc('SOW.pdf'), key: folder, folder })
    const twins = chosenFilesContext([filed('Final'), filed('Drafts')]).state
    expect(twins).toContain('Final')
    expect(twins).toContain('Drafts')
    const deep = 'Clients/Region/Year/Quarter/Department/Project/Contracts/Signed/Archive/'.repeat(
      2,
    )
    const many = Array.from({ length: 12 }, (_, i) => ({
      ...doc(`invoice-${i}.pdf`),
      key: `k${i}`,
      folder: deep,
    }))
    const sent = chosenFilesContext(many).state
    expect(sent.length).toBeLessThanOrEqual(1200)
    for (const one of many) expect(sent).toContain(one.name)
    const huge = Array.from({ length: 60 }, (_, i) => ({
      ...doc(`${'quarterly-board-report-'.repeat(2)}${i}.pdf`),
      key: `h${i}`,
    }))
    const cut = chosenFilesContext(huge).state
    expect(cut.length).toBeLessThanOrEqual(1200)
    expect(cut).toMatch(/and \d+ more not listed$/)
    expect(
      cut
        .split(' · ')
        .slice(0, -1)
        .every((name) => name.endsWith('.pdf')),
    ).toBe(true)
    expect(askAboutFilesLead([doc('a.docx'), doc('b.pdf')])).toBe('About these files:')
    expect(askAboutFilesLead([doc('a.docx')])).toBe('About this file:')
  })
})

describe('chosen files in the message box', () => {
  it('stay attached however the person rewrites the question', async () => {
    const { aboutFor } = await import('./composerContext')
    const about = {
      text: 'About these files:',
      about: { kind: 'documents' as const, title: '2 chosen files', files: ['a.docx', 'b.pdf'] },
    }
    expect(aboutFor({ run: null, about }, 'Compare the fees')).toBe(about)
    const meeting = { text: 'Brief me', about: { kind: 'meeting' as const, title: 'Standup' } }
    expect(aboutFor({ run: null, about: meeting }, 'Something else')).toBeNull()
  })
})
