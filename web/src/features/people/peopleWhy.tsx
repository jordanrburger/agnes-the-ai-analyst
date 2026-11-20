import type { ReactNode } from 'react'
import { OrgChartDots } from '../../patterns/OrgChart'
import {
  coverageWords,
  questionsWord,
  type LinesNode,
  type PeopleGroupMember,
  type PeopleSearchRow,
} from './model'
import { MAX_DOTS, fixWords } from './orgChartNodes'
import type { PeopleHighlight } from './peopleView'
import type { WhyColumn } from './PeopleTable'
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
  const dots = groups.slice(0, MAX_DOTS).flatMap((group) =>
    group.colour
      ? [
          {
            id: group.id,
            label: group.label,
            main: group.colour.main,
            mainDark: group.colour.mainDark,
          },
        ]
      : [],
  )
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <OrgChartDots dots={dots} more={Math.max(0, groups.length - MAX_DOTS)} />
      <span>{groups.map((group) => group.label).join(', ')}</span>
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
  if (hl === 'fixing')
    return {
      header: 'Needs fixing',
      cell: (row) => {
        const node = sources.reasons.get((row.email ?? '').toLowerCase())
        return node ? (fixWords(node) ?? null) : null
      },
    }
  return undefined
}
