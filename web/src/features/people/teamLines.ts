import { foldName, linesName, type LinesAnswer, type LinesNode } from './model'

export interface TeamLines {
  focus: LinesNode
  manager?: LinesNode
  trail: readonly LinesNode[]
  reports: readonly LinesNode[]
  agents: readonly LinesNode[]
  strays: readonly LinesNode[]
  others: readonly LinesNode[]
  othersMore: number
  topPeers: boolean
}

const byName = (a: LinesNode, b: LinesNode): number => {
  const left = foldName(linesName(a))
  const right = foldName(linesName(b))
  return left < right ? -1 : left > right ? 1 : 0
}

export function teamLinesOf(answer: LinesAnswer | undefined): TeamLines | undefined {
  if (!answer) return undefined
  const nodes = new Map(answer.nodes.map((node) => [node.id, node]))
  const children = new Map<string, LinesNode[]>()
  for (const node of answer.nodes) {
    if (!node.parent_id) continue
    children.set(node.parent_id, [...(children.get(node.parent_id) ?? []), node])
  }
  const roots = answer.root_ids.flatMap((id) => {
    const node = nodes.get(id)
    return node ? [node] : []
  })
  const focusId =
    answer.focus_id ?? roots.find((node) => node.kind === 'person')?.id ?? roots[0]?.id
  const focus = focusId ? nodes.get(focusId) : undefined
  if (!focus) return undefined
  const trail: LinesNode[] = []
  const seen = new Set<string>()
  for (
    let at: LinesNode | undefined = focus;
    at && !seen.has(at.id);
    at = at.parent_id ? nodes.get(at.parent_id) : undefined
  ) {
    seen.add(at.id)
    trail.unshift(at)
  }
  const below = children.get(focus.id) ?? []
  const agentsUnder = (node: LinesNode): LinesNode[] =>
    (children.get(node.id) ?? [])
      .filter((child) => child.kind === 'agent')
      .flatMap((child) => [child, ...agentsUnder(child)])
  return {
    focus,
    manager: trail.length > 1 ? trail[trail.length - 2] : undefined,
    trail,
    reports: below.filter((node) => node.kind === 'person').sort(byName),
    agents: (focus.kind === 'agent' ? [] : agentsUnder(focus)).sort(byName),
    strays: roots.filter((node) => node.kind === 'agent' && node.id !== focus.id).sort(byName),
    others: answer.focus_id
      ? []
      : roots.filter((node) => node.kind === 'person' && node.id !== focus.id),
    othersMore: answer.focus_id ? 0 : Math.max(0, answer.roots_total - answer.root_ids.length),
    topPeers: roots.some((node) => node.kind === 'person' && node.id !== focus.id),
  }
}
