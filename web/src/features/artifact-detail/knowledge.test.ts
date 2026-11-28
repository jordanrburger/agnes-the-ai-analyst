import { describe, expect, it } from 'vitest'
import { knowledgeMapColor } from '../../patterns'
import type { ContextGraph } from './api'
import {
  hasConnections,
  mapLinks,
  mapNodes,
  mapView,
  nodeCaption,
  initialView,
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

  it('sizes the centre over decisions over artifacts and counts each type for the legend', () => {
    const view = mapView(graph)
    const weight = (id: string) => view.nodes.find((n) => n.id === id)?.weight ?? 0
    expect(weight('a')).toBeGreaterThan(weight('d'))
    expect(weight('d')).toBeGreaterThan(weight('b'))
    expect(view.groups.map((g) => [g.key, g.count])).toEqual([
      ['center', 1],
      ['artifact', 1],
      ['decision', 1],
    ])
  })

  it('keeps a type in its colour when another type has no nodes', () => {
    const decisionsOnly = { ...graph, nodes: graph.nodes.filter((n) => n.id !== 'b') }
    expect(knowledgeMapColor(mapView(decisionsOnly).groups, 'decision')).toBe(
      knowledgeMapColor(mapView(graph).groups, 'decision'),
    )
  })

  it('lays a map of more than ten nodes out in rings', () => {
    expect(mapView(graph).rings).toBe(false)
    const big: ContextGraph = {
      ...graph,
      nodes: [
        ...graph.nodes,
        ...Array.from({ length: 20 }, (_, i) => ({
          id: `x${i}`,
          is_center: false,
          title: `Decision ${i}`,
          type: 'decision',
          outcome: 'accepted',
        })),
      ],
    }
    expect(mapView(big).rings).toBe(true)
  })
})

describe('rememberedView', () => {
  it('falls back to the map when storage is unavailable', () => {
    expect(() => rememberView('list')).not.toThrow()
    expect(rememberedView()).toBe('map')
  })
})

describe('initialView', () => {
  it('opens the list when a shared link carries a link-list search', () => {
    expect(initialView({ referenced_by_q: 'plan' })).toBe('list')
    expect(initialView({ view: 'connections' })).toBe('map')
  })
})
