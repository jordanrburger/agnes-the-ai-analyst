import { describe, expect, it } from 'vitest'
import { pickDraft, type Draft } from './api'
import { attributeConflicts, formOf, mergeTypes, saveType, specOf, type Types } from './model'

const types: Types = {
  nodes: {
    service: { synonyms: ['app'], attrs: { tier: { type: 'string' } } },
    system: { attrs: { code: { type: 'string', identity: true } } },
    team: {},
  },
  edges: {
    owned_by: { src: 'system', dst: 'team' },
    depends_on: { src: 'service', dst: 'system' },
  },
}

describe('ontology type edits', () => {
  it('keeps relationships pointing at an entity type through a rename', () => {
    const next = saveType(types, 'entity', 'system', 'platform', { description: 'x' })
    expect(Object.keys(next.nodes)).toEqual(['service', 'platform', 'team'])
    expect(next.edges.owned_by).toEqual({ src: 'platform', dst: 'team' })
    expect(next.edges.depends_on).toEqual({ src: 'service', dst: 'platform' })
  })

  it('moves attributes, other names and relationships on a merge', () => {
    const next = mergeTypes(types, 'entity', 'system', 'service')
    expect(next.nodes.system).toBeUndefined()
    expect(next.nodes.service).toEqual({
      synonyms: ['app', 'system'],
      attrs: { tier: { type: 'string' }, code: { type: 'string', identity: true } },
    })
    expect(next.edges.owned_by?.src).toBe('service')
    expect(next.edges.depends_on?.dst).toBe('service')
  })

  it('keeps lists that hold commas when their field was not edited', () => {
    const spec = { synonyms: ['Research, Development'], attrs: { code: { enum: ['a'] } } }
    const opened = formOf('lab', spec)
    expect(specOf('entity', { ...opened, description: 'x' }, opened, spec)).toEqual({
      ...spec,
      description: 'x',
    })
  })

  it('names the attributes a merge would redefine', () => {
    const both: Types = {
      nodes: {
        invoice: { attrs: { status: { type: 'string', enum: ['draft'] }, id: { type: 'string' } } },
        contract: {
          attrs: { status: { enum: ['active'], type: 'string' }, id: { type: 'string' } },
        },
      },
      edges: {},
    }
    expect(attributeConflicts(both, 'entity', 'invoice', 'contract')).toEqual([
      {
        name: 'status',
        kept: 'allowed values active; type string',
        lost: 'allowed values draft; type string',
      },
    ])
  })
})

it('keeps a draft with work in it, else opens a waiting or automatic one, never another person’s', () => {
  const draft = (id: string, extra: Partial<Draft> = {}) =>
    ({
      id,
      node_types: {},
      edge_types: {},
      suggestions: [],
      name: 'Untitled ontology',
      created_by: 'admin',
      ...extra,
    }) as Draft
  const empty = draft('empty')
  const typed = draft('typed', { node_types: { team: {} } })
  const automatic = draft('auto', { node_types: { team: {} }, created_by: null })
  const waiting = draft('waiting', {
    suggestions: [{ id: 's', kind: 'entity', name: 'x', spec: {} }],
  })
  expect(pickDraft([empty, typed, waiting], 'typed')?.id).toBe('typed')
  expect(pickDraft([empty, typed, waiting], 'empty')?.id).toBe('waiting')
  expect(pickDraft([draft('named', { name: 'ops' }), waiting], 'named')?.id).toBe('named')
  expect(pickDraft([typed, automatic], null)?.id).toBe('auto')
  expect(pickDraft([typed], null)).toBeNull()
})
