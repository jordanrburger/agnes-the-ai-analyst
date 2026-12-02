import type { KnowledgeMapGroup, KnowledgeMapLink, KnowledgeMapNode } from '../../patterns'
import type { ContextGraph } from './api'
import { artifactStatusWord } from './settings'

export const MAP_GROUPS: KnowledgeMapGroup[] = [
  { key: 'center', label: 'This artifact', one: 'This artifact' },
  { key: 'artifact', label: 'Artifacts', one: 'Artifact' },
  { key: 'decision', label: 'Decisions', one: 'Decision' },
]

const EDGE_LABEL: Record<string, string> = {
  related: 'Related',
  references: 'References',
  decision: 'Decision',
  supersedes: 'Supersedes',
}

type MapGroupKey = 'center' | 'artifact' | 'decision'

const NODE_WEIGHT: Record<MapGroupKey, number> = { center: 4, decision: 2, artifact: 1 }

export const MAP_HEIGHT = 540

export const RINGS_ABOVE = 10

const groupOf = (node: ContextGraph['nodes'][number]): MapGroupKey =>
  node.is_center ? 'center' : node.type === 'decision' ? 'decision' : 'artifact'

export const mapNodes = (graph: ContextGraph): KnowledgeMapNode[] =>
  graph.nodes.map((node) => ({
    id: node.id,
    label: node.type === 'decision' && node.superseded ? `${node.title} (superseded)` : node.title,
    group: groupOf(node),
    weight: NODE_WEIGHT[groupOf(node)],
  }))

export const mapGroups = (graph: ContextGraph): KnowledgeMapGroup[] =>
  MAP_GROUPS.map((group) => ({
    ...group,
    count: graph.nodes.filter((node) => groupOf(node) === group.key).length,
  }))

export const mapView = (graph: ContextGraph) => ({
  nodes: mapNodes(graph),
  links: mapLinks(graph),
  groups: mapGroups(graph),
  rings: graph.nodes.length > RINGS_ABOVE,
})

export const mapLinks = (graph: ContextGraph): KnowledgeMapLink[] =>
  graph.edges.map((edge) => ({
    source: edge.source,
    target: edge.target,
    label: EDGE_LABEL[edge.kind] ?? edge.kind,
  }))

export const hasConnections = (graph: ContextGraph) =>
  graph.nodes.length >= 2 && graph.edges.length > 0

export const nodeCaption = (graph: ContextGraph, id: string): string => {
  const node = graph.nodes.find((n) => n.id === id)
  if (!node) return ''
  if (node.is_center) return 'This artifact'
  if (node.type === 'decision')
    return [
      'Decision',
      node.outcome ? node.outcome[0]?.toUpperCase() + node.outcome.slice(1) : null,
      node.superseded ? 'superseded' : null,
    ]
      .filter(Boolean)
      .join(' · ')
  const word = artifactStatusWord(node.status)
  return word ? `Artifact · ${word}` : 'Artifact'
}

export type KnowledgeView = 'map' | 'list'

const VIEW_KEY = 'agnes.artifact.connections.view'

export const isKnowledgeView = (value: unknown): value is KnowledgeView =>
  value === 'map' || value === 'list'

export function rememberedView(): KnowledgeView {
  try {
    const stored = window.localStorage.getItem(VIEW_KEY)
    return isKnowledgeView(stored) ? stored : 'map'
  } catch {
    return 'map'
  }
}

export const LINK_SEARCH = {
  related: 'related_q',
  references: 'references_q',
  referencedBy: 'referenced_by_q',
} as const

export function initialView(search: Record<string, unknown>): KnowledgeView {
  const linkSearched = Object.values(LINK_SEARCH).some(
    (param) => typeof search[param] === 'string' && String(search[param]).trim() !== '',
  )
  return linkSearched ? 'list' : rememberedView()
}

export function rememberView(view: KnowledgeView): void {
  try {
    window.localStorage.setItem(VIEW_KEY, view)
  } catch {
    return
  }
}
