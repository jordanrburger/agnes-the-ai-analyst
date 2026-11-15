import { StatusMark } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { OrgChartNode, OrgChartTree } from '../../patterns/OrgChart'
import { stubCount } from '../../patterns/orgChartLayout'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import {
  agentHref,
  lineCounts,
  linesMissing,
  linesName,
  needsWord,
  personHref,
  personName,
  personStatusLabel,
  type PersonRef,
  type LinesNode,
  type LinesTree,
} from './model'
import { AgentBadge, PersonFace } from './PeopleTable'

export function accountable(node: LinesNode): PersonRef | null {
  const ref = node.agent?.accountable
  return ref ? { email: ref.email, user_id: ref.user_id ?? null, name: ref.name ?? null } : null
}

export function photoHref(email: string): string {
  return `/api/directory/people/${encodeURIComponent(email)}/photo`
}

export function nodeHref(node: LinesNode): string {
  return node.kind === 'agent'
    ? agentHref(node.id.slice('agent:'.length))
    : personHref(node.email ?? node.id.slice('person:'.length))
}

export function Mark({ node }: { node: LinesNode }) {
  if (node.kind === 'agent')
    return (
      <AgentAvatar
        seed={node.id.slice('agent:'.length)}
        size={32}
        outline={node.agent?.status === 'draft'}
      />
    )
  return <PersonFace person={{ name: node.name ?? null, email: node.email ?? '' }} />
}

export function chartSub(node: LinesNode): string | undefined {
  if (node.kind === 'agent') {
    const owner = accountable(node)
    const answers = owner ? `Accountable: ${personName(owner)}` : (node.title ?? undefined)
    return node.agent?.leads_unit ? ['Agent-led', answers].filter(Boolean).join(' · ') : answers
  }
  const parts = [node.title, node.unit].filter((part): part is string => Boolean(part))
  return parts.length > 0 ? parts.join(' · ') : undefined
}

export function chartCounts(node: LinesNode): string | null {
  if (node.kind === 'agent')
    return node.children_count > 0 ? pluralize(node.children_count, 'agent', 'agents') : null
  const { reports, agents } = lineCounts(node)
  if (agents) {
    return [
      reports > 0 ? pluralize(reports, 'report', 'reports') : null,
      pluralize(agents, 'agent', 'agents'),
    ]
      .filter(Boolean)
      .join(' · ')
  }
  if (node.children_count === 0) return null
  const inAll =
    node.descendants_count > node.children_count
      ? ` · ${formatNumber(node.descendants_count)} in all`
      : ''
  return `${pluralize(reports, 'report', 'reports')}${inAll}`
}

export function chartNote(node: LinesNode, open: boolean): string | undefined {
  const status = personStatusLabel(node)
  if (status) return status
  const count = chartCounts(node)
  if (!count) return undefined
  return open ? count : `+ ${count}`
}

export function moreLabel(node: LinesNode, shown: number, missing: number): string {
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
): OrgChartNode {
  const name = linesName(node)
  const owner = accountable(node)
  const unit = node.agent?.leads_unit
  const word =
    node.kind === 'agent' ? needsWord(node.agent?.needs ?? null, accountable(node)) : null
  const sub = chartSub(node)
  const note = chartNote(node, open || node.children_count === 0)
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
    photoUrl:
      node.kind === 'person' && node.has_photo && node.email ? photoHref(node.email) : undefined,
    unit: node.kind === 'person' ? (node.unit ?? undefined) : undefined,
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
): OrgChartTree {
  return {
    nodes: new Map(
      [...tree.nodes].map(([id, node]) => [
        id,
        chartNode(node, tree, you, node.children_count > 0 && isOpen(id)),
      ]),
    ),
    children: tree.children,
    roots: tree.roots,
  }
}
