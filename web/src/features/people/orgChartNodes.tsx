import { StatusMark } from '../../patterns'
import type { OrgChartNode, OrgChartTree } from '../../patterns/OrgChart'
import { stubCount } from '../../patterns/orgChartLayout'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { Mark, accountable, nodeHref } from './LinesTree'
import {
  linesMissing,
  linesName,
  needsWord,
  personName,
  personStatusLabel,
  type LinesNode,
  type LinesTree,
} from './model'
import { AgentBadge } from './PeopleTable'

export function chartSub(node: LinesNode): string | undefined {
  if (node.kind === 'agent') {
    const owner = accountable(node)
    const answers = owner ? `Accountable: ${personName(owner)}` : (node.title ?? undefined)
    return node.agent?.leads_unit ? ['Agent-led', answers].filter(Boolean).join(' · ') : answers
  }
  const parts = [node.title, node.unit].filter((part): part is string => Boolean(part))
  return parts.length > 0 ? parts.join(' · ') : undefined
}

export function chartCounts(node: LinesNode, tree: LinesTree, agentsShown: boolean): string | null {
  if (node.children_count === 0) return null
  if (node.kind === 'agent') return pluralize(node.children_count, 'agent', 'agents')
  const inAll =
    node.descendants_count > node.children_count
      ? ` · ${formatNumber(node.descendants_count)} in all`
      : ''
  if (!agentsShown) return `${pluralize(node.children_count, 'report', 'reports')}${inAll}`
  if (!node.children_included) return `${formatNumber(node.children_count)} under it${inAll}`
  const kids = (tree.children.get(node.id) ?? []).map((id) => tree.nodes.get(id))
  const agents = kids.filter((kid) => kid?.kind === 'agent').length
  const people = kids.length - agents
  if (agents === 0) return `${pluralize(people, 'report', 'reports')}${inAll}`
  return [
    people > 0 ? pluralize(people, 'report', 'reports') : null,
    pluralize(agents, 'agent', 'agents'),
  ]
    .filter(Boolean)
    .join(' · ')
}

export function chartNote(
  node: LinesNode,
  open: boolean,
  tree: LinesTree,
  agentsShown: boolean,
): string | undefined {
  const status = personStatusLabel(node)
  if (status) return status
  const count = chartCounts(node, tree, agentsShown)
  if (!count) return undefined
  return open ? count : `+ ${count}`
}

function moreLabel(node: LinesNode, shown: number, missing: number): string {
  const word = node.kind === 'agent' ? 'agent' : 'direct report'
  return shown > 0
    ? `Show ${formatNumber(missing)} more`
    : `Show ${pluralize(missing, word, `${word}s`)}`
}

function chartNode(
  node: LinesNode,
  tree: LinesTree,
  you: string | undefined,
  open: boolean,
  agentsShown: boolean,
): OrgChartNode {
  const name = linesName(node)
  const owner = accountable(node)
  const unit = node.agent?.leads_unit
  const word =
    node.kind === 'agent' ? needsWord(node.agent?.needs ?? null, accountable(node)) : null
  const sub = chartSub(node)
  const note = chartNote(node, open, tree, agentsShown)
  const missing = linesMissing(node, tree)
  const shown = tree.children.get(node.id)?.length ?? 0
  const base = {
    childCount: node.children_count,
    missing,
  }
  return {
    id: node.id,
    kind: node.kind === 'agent' ? 'accent' : 'card',
    title: node.id === you ? `${name} (you)` : name,
    badges: (
      <>
        {node.kind === 'agent' && !unit && <AgentBadge />}
        {word && <StatusMark quiet tone="needs-you" label={word} />}
      </>
    ),
    avatar: <Mark node={node} />,
    subtitle: sub,
    note,
    noteTone: personStatusLabel(node) ? 'warning' : undefined,
    tooltip: [name, sub, note].filter(Boolean).join(' · '),
    href: nodeHref(node),
    current: node.id === you,
    group: unit
      ? {
          title: unit.name,
          caption: 'agent-led unit',
          detail: `led by ${name}${owner ? ` · accountable ${personName(owner)}` : ''}`,
        }
      : undefined,
    ...base,
    toggleLabel: `Who is under ${name}`,
    groupLabel: `Under ${name}`,
    loadingLabel: `Loading who is under ${name}`,
    moreLabel: moreLabel(node, shown, missing),
    stubLabel: `+ ${formatNumber(stubCount({ childCount: node.children_count }))} more here`,
  }
}

export function toChartTree(
  tree: LinesTree,
  you: string | undefined,
  isOpen: (id: string) => boolean,
  agentsShown: boolean,
): OrgChartTree {
  return {
    nodes: new Map(
      [...tree.nodes].map(([id, node]) => [
        id,
        chartNode(node, tree, you, node.children_count > 0 && isOpen(id), agentsShown),
      ]),
    ),
    children: tree.children,
    roots: tree.roots,
  }
}
