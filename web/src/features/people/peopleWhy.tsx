import type { ReactNode } from 'react'
import { OrgChartDots } from '../../patterns/OrgChart'
import { awayUntil } from './away'
import {
  coverageWords,
  questionsWord,
  type LinesNode,
  type PeopleGroupMember,
  type PeopleSearchRow,
} from './model'
import { fixWords, groupDots } from './orgChartNodes'
import { HIGHLIGHT_LABELS, HIGHLIGHT_OF_LENS } from './peopleScope'
import type { PeopleHighlight } from './peopleView'
import type { WhyColumn } from './PeopleTable'
import { rowReasonKey } from './useFixingRows'
import type { LayerGroup } from './useGroupsLayer'

export function rowOfMember(member: PeopleGroupMember): PeopleSearchRow {
  return {
    kind: 'person',
    key: member.email,
    name: member.name ?? null,
    email: member.email,
    user_id: member.user_id ?? null,
    in_directory: member.in_directory,
    title: member.title ?? null,
    unit: member.unit ?? null,
    unit_path: member.unit_path ?? null,
    manager: null,
    accountable: null,
    under: null,
    responsibilities: [],
    matched_responsibility: null,
    agent_count: 0,
    agent: null,
    status: member.status,
    not_reported_by: member.not_reported_by ?? null,
    not_reported_since: member.not_reported_since ?? null,
  }
}

function GroupsCell({ groups }: { groups: readonly LayerGroup[] }): ReactNode {
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <OrgChartDots dots={groupDots(groups)} />
      <span>{groups.flatMap((group) => (group.label ? [group.label] : [])).join(', ')}</span>
    </span>
  )
}

export function whyColumn(
  hl: PeopleHighlight | undefined,
  sources: {
    membership: ReadonlyMap<string, readonly LayerGroup[]>
    reasons: ReadonlyMap<string, LinesNode>
  },
): WhyColumn | undefined {
  if (hl === 'groups')
    return {
      header: 'Groups',
      cell: (row) => (
        <GroupsCell groups={sources.membership.get((row.email ?? '').toLowerCase()) ?? []} />
      ),
    }
  if (hl === 'questions') return { header: 'Questions', cell: (row) => questionsWord(row) ?? null }
  if (hl === 'gaps') return { header: 'Gap', cell: (row) => coverageWords(row) ?? null }
  if (hl === 'away')
    return { header: 'Away until', cell: (row) => awayUntil(row.away) ?? null, width: '170px' }
  if (hl === 'fixing')
    return {
      header: 'Needs fixing',
      cell: (row) => {
        const node = sources.reasons.get(rowReasonKey(row))
        return node ? (fixWords(node) ?? null) : null
      },
    }
  return undefined
}

export interface WhySources {
  membership: ReadonlyMap<string, readonly LayerGroup[]>
  reasons: ReadonlyMap<string, LinesNode>
}

export function litFor(
  row: PeopleSearchRow,
  lit: readonly PeopleHighlight[],
  sources: WhySources,
): string[] {
  const from = new Set<PeopleHighlight>()
  for (const name of row.matched_views ?? []) {
    const hl = HIGHLIGHT_OF_LENS[name]
    if (hl) from.add(hl)
  }
  if ((sources.membership.get((row.email ?? '').toLowerCase()) ?? []).length > 0) from.add('groups')
  if (sources.reasons.has(rowReasonKey(row))) from.add('fixing')
  return lit.filter((hl) => from.has(hl)).map((hl) => HIGHLIGHT_LABELS[hl])
}

export function whyColumns(lit: readonly PeopleHighlight[], sources: WhySources): WhyColumn[] {
  const columns = lit.flatMap((hl) => {
    const column = whyColumn(hl, sources)
    return column ? [column] : []
  })
  if (lit.length < 2) return columns
  return [
    { header: 'Lit for', cell: (row) => litFor(row, lit, sources).join(', ') || null },
    ...columns,
  ]
}
