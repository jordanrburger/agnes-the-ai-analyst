import { describe, expect, it } from 'vitest'
import type { ContextGraph } from './api'
import {
  hasConnections,
  mapLinks,
  mapNodes,
  nodeCaption,
  rememberView,
  rememberedView,
} from './knowledge'

const graph: ContextGraph = {
  nodes: [
    { id: 'a', is_center: true, title: 'This', type: 'artifact' },
    { id: 'b', is_center: false, title: 'Other', type: 'artifact', status: 'final' },
    {
      id: 'd',
      is_center: false,
      title: 'Ship',
      type: 'decision',
      outcome: 'accepted',
      superseded: true,
    },
  ],
  edges: [{ source: 'a', target: 'b', kind: 'related' }],
}

describe('artifact knowledge map', () => {
  it('groups the centre, artifacts and decisions', () => {
    expect(mapNodes(graph).map((n) => n.group)).toEqual(['center', 'artifact', 'decision'])
    expect(mapNodes(graph)[2]?.label).toBe('Ship (superseded)')
    expect(mapLinks(graph)[0]?.label).toBe('Related')
  })

  it('describes a selected node', () => {
    expect(nodeCaption(graph, 'b')).toBe('Artifact · Final')
    expect(nodeCaption(graph, 'd')).toBe('Decision · Accepted · superseded')
    expect(hasConnections(graph)).toBe(true)
  })
})

describe('rememberedView', () => {
  it('falls back to the map when storage is unavailable', () => {
    expect(() => rememberView('list')).not.toThrow()
    expect(rememberedView()).toBe('map')
  })
})
