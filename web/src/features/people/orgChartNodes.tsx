import { Badge } from '@keboola/design'
import { StatusMark } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { OrgChartNode, OrgChartTree } from '../../patterns/OrgChart'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import {
  agentHref,
  coverageWords,
  lineCounts,
  linesMissing,
  linesName,
  needsWord,
  personHref,
  personName,
  personStatusLabel,
  questionsWord,
  type PersonRef,
  type LinesNode,
  type LinesTree,
} from './model'
import { awayLine } from './away'
import { AgentBadge, PersonFace } from './PeopleTable'
import type { PeopleGroup } from './peopleView'
import { HIGHLIGHT_LABELS, HIGHLIGHT_OF_LENS } from './peopleScope'
import type { LayerGroup } from './useGroupsLayer'

const NAMED_GROUPS = 2

export interface ChartLayer {
  membership: ReadonlyMap<string, readonly LayerGroup[]>
  hovered?: string
}

export interface ChartLens {
  layer?: ChartLayer
  groups?: readonly PeopleGroup[]
  accessGroups?: readonly string[]
  unit?: string
  onOpenPerson?: (email: string) => void
  onOpenAgent?: (id: string) => void
}

export const lensGroups = (lens: ChartLens | undefined): readonly PeopleGroup[] =>
  (lens?.groups ?? []).filter((group) => group !== 'access_group' || lens?.accessGroups?.length)

export const lensOn = (lens: ChartLens | undefined): boolean =>
  Boolean(lens && (lens.unit || lensGroups(lens).length > 0))

const onlyLens = (lens: ChartLens | undefined): PeopleGroup | undefined => {
  const groups = lensGroups(lens)
  return groups.length === 1 ? groups[0] : undefined
}

export const SEVERAL_NOUNS = ['match', 'matches'] as const

export const LENS_NOUNS: Record<PeopleGroup | 'unit', readonly [string, string]> = {
  access_group: ['member', 'members'],
  agents: ['agent', 'agents'],
  leads: ['lead', 'leads'],
  my_unit: ['person', 'people'],
  needs_fixing: ['card to fix', 'cards to fix'],
  operations: ['person agents asked', 'people agents asked'],
  coverage: ['gap', 'gaps'],
  away: ['person away', 'people away'],
  unit: ['person', 'people'],
}

export function lensNoun(lens: ChartLens | undefined): readonly [string, string] {
  const groups = lensGroups(lens)
  if (groups.length > 1) return SEVERAL_NOUNS
  return LENS_NOUNS[groups[0] ?? 'unit']
}

const FIX_WORDS: Record<string, string> = {
  manager_not_listed: "Manager isn't in the directory",
  manager_cycle: 'Reports in a loop',
  no_manager: 'No manager and nobody under them',
  accountable_not_listed: "Accountable person isn't in the directory",
}

export function fixWords(node: LinesNode): string | undefined {
  const reason = node.fix_reason
  if (!reason) return undefined
  return FIX_WORDS[reason] ?? personStatusLabel(node) ?? undefined
}

export function groupDots(groups: readonly LayerGroup[]) {
  return groups.flatMap((group) =>
    group.colour
      ? [
          {
            id: group.id,
            label: group.label ?? '',
            main: group.colour.main,
            mainDark: group.colour.mainDark,
            slot: group.slot,
          },
        ]
      : [],
  )
}

export function groupsLabel(groups: readonly LayerGroup[]): string | undefined {
  const names = groups.flatMap((group) => (group.label ? [group.label] : []))
  if (names.length === 0) return undefined
  const rest = names.length - NAMED_GROUPS
  return `${pluralWord(names.length, 'Group', 'Groups')}: ${names.slice(0, NAMED_GROUPS).join(', ')}${rest > 0 ? ` and ${formatNumber(rest)} more` : ''}`
}

export function heatOf(count: number | null | undefined): 1 | 2 | 3 | undefined {
  if (!count || count < 1) return undefined
  return count >= 10 ? 3 : count >= 3 ? 2 : 1
}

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

export function Mark({ node, size = 32 }: { node: LinesNode; size?: number }) {
  if (node.kind === 'agent')
    return (
      <AgentAvatar
        seed={node.id.slice('agent:'.length)}
        size={size}
        outline={node.agent?.status === 'draft'}
      />
    )
  return (
    <PersonFace person={{ name: node.name ?? null, email: node.email ?? '' }} size={size} neutral />
  )
}

export function chartSub(node: LinesNode): string | undefined {
  if (node.kind === 'agent') {
    const owner = accountable(node)
    const answers = owner ? `Accountable: ${personName(owner)}` : (node.title ?? undefined)
    return node.agent?.leads_unit ? ['Agent-led', answers].filter(Boolean).join(' · ') : answers
  }
  return node.title ?? node.unit ?? undefined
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

export function chartNote(node: LinesNode): string | undefined {
  return personStatusLabel(node) ?? undefined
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
  lens: ChartLens | undefined,
): OrgChartNode {
  const name = linesName(node)
  const owner = accountable(node)
  const unit = node.agent?.leads_unit
  const word =
    node.kind === 'agent' ? needsWord(node.agent?.needs ?? null, accountable(node)) : null
  const sub = chartSub(node)
  const on = lensOn(lens)
  const lenses = lensGroups(lens)
  const single = onlyLens(lens)
  const matched = new Set(node.highlight_lenses ?? [])
  const by = (group: PeopleGroup): boolean =>
    lenses.includes(group) && (single === group || matched.has(group))
  const fix = by('needs_fixing')
    ? fixWords(node)
    : by('coverage')
      ? coverageWords(node)
      : by('operations')
        ? questionsWord(node)
        : by('away')
          ? awayLine(node.away)
          : undefined
  const litFor =
    lenses.length > 1 && node.highlight_match
      ? (node.highlight_lenses ?? []).flatMap((name) => {
          const hl = HIGHLIGHT_OF_LENS[name]
          return hl && hl !== 'away' ? [HIGHLIGHT_LABELS[hl]] : []
        })
      : []
  const [one, many] = lensNoun(lens)
  const below =
    on && (node.highlight_below ?? 0) > 0
      ? ` · ${pluralize(node.highlight_below ?? 0, one, many)} below`
      : ''
  const counted = chartNote(node)
  const counts = lineCounts(node)
  const facts = chartCounts(node)
  const note =
    fix ?? (counted || below ? `${counted ?? ''}${counted ? below : below.slice(3)}` : undefined)
  const slim = node.kind === 'agent' && node.children_count === 0 && !unit && !note
  const layer = lens?.layer
  const memberOf =
    layer && node.kind === 'person' && node.email
      ? (layer.membership.get(node.email.toLowerCase()) ?? [])
      : []
  const lit = layer
    ? layer.hovered
      ? memberOf.some((group) => group.id === layer.hovered)
      : on
        ? Boolean(node.highlight_match)
        : memberOf.length > 0 || layer.membership.size === 0
    : undefined
  const dotsLabel = groupsLabel(memberOf)
  const away = awayLine(node.away)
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
        {node.kind === 'agent' && !unit && !slim && <AgentBadge />}
        {word && <StatusMark quiet tone="needs-you" label={word} />}
        {node.away?.today && <StatusMark quiet tone="paused" label="Away" />}
        {litFor.map((label) => (
          <Badge key={label} variant="tag" color="gray-inverse">
            {label}
          </Badge>
        ))}
      </>
    ),
    avatar: <Mark node={node} size={slim ? 20 : 28} />,
    photoUrl:
      node.kind === 'person' && node.has_photo && node.email ? photoHref(node.email) : undefined,
    slim,
    reports: node.kind === 'person' ? counts.reports : undefined,
    agents: node.kind === 'person' ? (counts.agents ?? 0) : node.children_count,
    countsLabel: facts ?? undefined,
    details:
      node.kind === 'person'
        ? [node.title ? node.unit : undefined, node.email, note === away ? undefined : away].filter(
            (line): line is string => Boolean(line),
          )
        : undefined,
    subtitle: sub,
    note,
    noteTone:
      single === 'operations' || (single === 'away' && fix)
        ? undefined
        : fix || personStatusLabel(node)
          ? 'warning'
          : undefined,
    heat: single === 'operations' ? heatOf(node.operations_count) : undefined,
    muted: layer ? !lit : on && !node.highlight_match,
    dots: groupDots(memberOf),
    dotsLabel,
    matchesBelow: on ? (node.highlight_below ?? 0) : undefined,
    tooltip: [
      name,
      sub,
      node.kind === 'person' && node.title ? node.unit : undefined,
      facts,
      note,
      note === away ? undefined : away,
      dotsLabel,
    ]
      .filter(Boolean)
      .join(' · '),
    ...(node.kind === 'person' && node.email && lens?.onOpenPerson
      ? { onOpen: () => lens.onOpenPerson?.(node.email ?? '') }
      : node.kind === 'agent' && lens?.onOpenAgent
        ? { onOpen: () => lens.onOpenAgent?.(node.id.slice('agent:'.length)) }
        : { href: nodeHref(node) }),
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
  }
}

export function toChartTree(
  tree: LinesTree,
  you: string | undefined,
  lens?: ChartLens,
): OrgChartTree {
  return {
    nodes: new Map([...tree.nodes].map(([id, node]) => [id, chartNode(node, tree, you, lens)])),
    children: tree.children,
    roots: tree.roots,
  }
}
