import { describe, expect, it } from 'vitest'
import { dropType, mergeTypes, restoreTypes, saveType, type Types } from './model'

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
    const back = restoreTypes(left, removed)
    expect(back.nodes.team).toEqual({})
    expect(back.edges.owned_by).toEqual(types.edges.owned_by)
  })
})
