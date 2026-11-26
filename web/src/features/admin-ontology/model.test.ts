import { describe, expect, it } from 'vitest'
import {
  attributeConflicts,
  dropType,
  formOf,
  mergeTypes,
  restoreTypes,
  saveType,
  specOf,
  type Types,
} from './model'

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

  it('drops an entity type with the relationships that used it, and restores both', () => {
    const { types: left, removed } = dropType(types, 'entity', 'team')
    expect(Object.keys(left.edges)).toEqual(['depends_on'])
    const { types: back, skipped } = restoreTypes(left, removed)
    expect(back.nodes.team).toEqual({})
    expect(back.edges.owned_by).toEqual(types.edges.owned_by)
    expect(skipped).toEqual([])
  })

  it('leaves out a restored relationship whose other end was dropped meanwhile', () => {
    const first = dropType(types, 'entity', 'service')
    const second = dropType(first.types, 'entity', 'system')
    const { types: back, skipped } = restoreTypes(second.types, first.removed)
    expect(Object.keys(back.edges)).toEqual([])
    expect(skipped).toEqual([{ name: 'depends_on', missing: ['system'] }])

    const wild = { nodes: { a: {} }, edges: { any: { src: '*', dst: 'a' } } }
    const dropped = dropType(wild, 'entity', 'a')
    expect(restoreTypes(dropped.types, dropped.removed).types.edges).toEqual(wild.edges)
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
