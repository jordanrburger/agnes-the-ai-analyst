import { describe, expect, it } from 'vitest'
import type { ApiClient } from '../../api/client'
import { rankKnowledgeMatches } from '../../patterns'
import {
  claimsByDocument,
  factLabel,
  mergeMatches,
  entitySummary,
  groupConnections,
  knowledgeApi,
  refusedByViewAs,
  subjectFacts,
  type GraphClaim,
  type GraphSubject,
  type KnowledgeNeighbourhood,
} from './knowledge'

const person: GraphSubject = {
  id: 'p1',
  type: 'person',
  attrs: { name: { value: 'Christine Taylor' }, title: { value: 'Engineer' } },
}
const engagement = (id: string, name: string): GraphSubject => ({
  id,
  type: 'engagement',
  attrs: { name: { value: name } },
})
const doc = (id: string): GraphSubject => ({ id, type: 'document', aliases: [`document:${id}`] })

const neighbourhood: KnowledgeNeighbourhood = {
  subjects: new Map(
    [
      person,
      engagement('e1', 'P017 Quarry'),
      engagement('e2', 'P022 vantage'),
      engagement('e3', 'Project Willow'),
      doc('7b3af60965ec974b'),
    ].map((s) => [s.id, s]),
  ),
  edges: [
    { id: 'a', src: 'p1', dst: 'e1', type: 'worked_on', attrs: { role: { value: 'Presenter' } } },
    { id: 'b', src: 'p1', dst: 'e2', type: 'worked_on' },
    { id: 'c', src: 'p1', dst: 'e3', type: 'worked_on' },
    { id: 'd', src: 'p1', dst: '7b3af60965ec974b', type: 'evidenced_by' },
  ],
}

const claim = (id: string, file: string, name: string, quote: string): GraphClaim => ({
  id,
  corpus_id: 'col',
  corpus_file_id: file,
  document: { name },
  quote,
})

describe('knowledge panel helpers', () => {
  it('groups connections by kind and leaves unnamed documents to the sources list', () => {
    const groups = groupConnections('p1', neighbourhood, false)
    expect(groups.map((g) => g.type)).toEqual(['engagement'])
    expect(groups[0]!.connections.map((c) => c.role)).toEqual(['Presenter', null, null])
  })

  it('keeps documents when the selected thing is a document', () => {
    expect(groupConnections('p1', neighbourhood, true).map((g) => g.type)).toContain('document')
  })

  it('names what it connects to and how many documents mention it', () => {
    const groups = groupConnections('p1', neighbourhood, false)
    const text = entitySummary(person, groups, 4) ?? ''
    for (const name of ['P017 Quarry', 'P022 vantage', 'Project Willow', '4']) {
      expect(text).toContain(name)
    }
    expect(text).not.toContain('7b3af60965ec974b')
    expect(subjectFacts(person, { inSummary: true })).toEqual([])
  })

  it('keeps facts the summary does not state', () => {
    const both: GraphSubject = {
      ...person,
      attrs: { ...person.attrs, role: { value: 'Presenter' }, org: { value: '' } },
    }
    expect(subjectFacts(both, { inSummary: true }).map((f) => f.label)).toEqual(['Role', 'Org'])
  })

  it('has no summary when nothing is known', () => {
    expect(entitySummary({ id: 'x', type: 'person' }, [], 0)).toBeNull()
  })

  it('uses the extracted summary and keeps the other facts', () => {
    const withProse = { ...person, attrs: { ...person.attrs, summary: { value: 'Leads design.' } } }
    expect(entitySummary(withProse, [], 2)).toBe(withProse.attrs.summary.value)
    expect(subjectFacts(withProse, { inSummary: true }).map((f) => f.label)).toEqual(['Title'])
  })

  it('groups quotes under their document', () => {
    const groups = claimsByDocument([
      claim('1', 'f1', 'Design Review.md', 'Presenter: Christine Taylor'),
      claim('2', 'f2', 'Kickoff.md', 'Christine joins'),
      claim('3', 'f1', 'Design Review.md', 'Christine walked through it'),
      claim('4', 'f1', 'Design Review.md', 'Presenter: Christine Taylor'),
    ])
    expect(groups.map((g) => [g.name, g.claims.length])).toEqual([
      ['Design Review.md', 2],
      ['Kickoff.md', 1],
    ])
  })

  it('ranks names that start with the search above names that only contain it', () => {
    const nodes = [
      { id: 'a', label: 'Alpine Grid', group: 'client', weight: 9 },
      { id: 'p', label: 'Pinecrest Care', group: 'client', weight: 1 },
      { id: 'e', label: 'Pinecrest Care Pricing analytics', group: 'engagement', weight: 3 },
    ]
    expect(rankKnowledgeMatches('pine', nodes).map((n) => n.id)).toEqual(['p', 'e', 'a'])
    expect(rankKnowledgeMatches('  ', nodes)).toEqual([])
  })

  it('names money and percentage facts with their unit', () => {
    expect(factLabel('value_eur_k')).toBe('Value (EUR k)')
    expect(factLabel('margin_pct')).toBe('Margin (%)')
    expect(factLabel('status')).toBe('Status')
  })

  it('finds names when every separate word matches, ignoring accents', () => {
    const nodes = [
      { id: 'p', label: 'Pinecrest Care', group: 'client' },
      { id: 'l', label: 'Lucie Horáková', group: 'person' },
    ]
    expect(rankKnowledgeMatches('pine care', nodes).map((n) => n.id)).toEqual(['p'])
    expect(rankKnowledgeMatches('horakova', nodes).map((n) => n.id)).toEqual(['l'])
  })

  it('keeps a description that the summary does not show', () => {
    const both: GraphSubject = {
      ...person,
      attrs: {
        ...person.attrs,
        summary: { value: 'Leads design.' },
        description: { value: 'Joined in 2024.' },
      },
    }
    expect(subjectFacts(both, { inSummary: true }).map((f) => f.label)).toContain('Description')
  })

  it('says at least when more quotes exist than were loaded', () => {
    const groups = groupConnections('p1', neighbourhood, false)
    expect(entitySummary(person, groups, 3, true)).toContain('at least 3')
  })

  it('keeps server matches found by alias, even when the map already has eight name matches', () => {
    const local = Array.from({ length: 9 }, (_, i) => ({
      id: `n${i}`,
      label: `Pine project ${i}`,
      group: 'engagement',
    }))
    const alias = { id: 'acme', type: 'client', attrs: { name: { value: 'Acme Corporation' } } }
    const shown = mergeMatches(
      'pine',
      [...local, { id: 'acme', label: 'Acme Corporation', group: 'client' }],
      [alias],
    )
    expect(shown).toHaveLength(8)
    expect(shown.map((n) => n.id)).toContain('acme')
  })
})

describe('knowledge overview', () => {
  const typeMap = {
    types: [{ type: 'person', count: 2 }],
    total: 2,
    edge_types: [
      { type: 'worked_on', count: 1 },
      { type: 'leads', count: 1 },
    ],
  }
  const client = (post: (path: string, body: { edge_type?: string }) => unknown) =>
    ({
      GET: async () => ({ data: typeMap, response: new Response() }),
      POST: async (path: string, { body }: { body: { edge_type?: string } }) =>
        post(path, body) ?? {
          error: { error: 'view_as_read_only', detail: 'read-only' },
          response: new Response(null, { status: 403 }),
        },
    }) as unknown as ApiClient

  it('rejects when every graph read fails, and keeps what a partial failure still found', async () => {
    const failing = knowledgeApi(client(() => null)).overview()
    await expect(failing).rejects.toSatisfy(refusedByViewAs)

    const partial = await knowledgeApi(
      client((_path, body) =>
        body.edge_type === 'leads'
          ? { data: { nodes: [person], edges: [] }, response: new Response() }
          : null,
      ),
    ).overview()
    expect(partial.nodes.map((n) => n.id)).toEqual(['p1'])
  })
})
