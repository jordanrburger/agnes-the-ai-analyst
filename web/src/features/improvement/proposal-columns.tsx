import { Badge } from '@keboola/design'
import { AppLink, type Column, type Facet } from '../../patterns'
import {
  ACTION_LABELS,
  CheckBadge,
  formatDay,
  label,
  narrowAudienceHint,
  TARGET_LABELS,
  WAITING_STATUSES,
} from './format'
import { proposalPath } from './paths'
import type { Domain, ProposalSummary } from './types'

export type ProposalView = 'waiting' | 'applied' | 'rejected'

export const PROPOSAL_VIEWS: readonly { id: ProposalView; label: string }[] = [
  { id: 'waiting', label: 'Waiting' },
  { id: 'applied', label: 'Applied' },
  { id: 'rejected', label: 'Rejected' },
]

export function inView(row: ProposalSummary, view: ProposalView): boolean {
  if (view === 'waiting') return WAITING_STATUSES.includes(row.status)
  return row.status === view
}

export function proposalTitle(row: ProposalSummary): string {
  return row.semantic ? row.semantic.address || row.title : row.title
}

export function matchesProposal(row: ProposalSummary, term: string): boolean {
  const needle = term.trim().toLowerCase()
  if (!needle) return true
  return [row.title, row.statement, row.subject, row.semantic?.new_text ?? '']
    .join(' ')
    .toLowerCase()
    .includes(needle)
}

export function proposalFacets(domains: Domain[], showTarget: boolean): Facet<ProposalSummary>[] {
  const names = new Map(domains.map((d) => [d.id, d.name]))
  const facets: Facet<ProposalSummary>[] = [
    {
      key: 'action',
      label: 'Action',
      values: (row) => [label(ACTION_LABELS, row.action)],
    },
    {
      key: 'domain',
      label: 'Domain',
      multi: true,
      values: (row) => row.domain_ids.map((id) => names.get(id) ?? id),
    },
  ]
  if (showTarget)
    facets.unshift({
      key: 'target',
      label: 'Target',
      values: (row) => [label(TARGET_LABELS, row.target_kind)],
    })
  return facets
}

export function proposalColumns(showTarget: boolean): Column<ProposalSummary>[] {
  const columns: Column<ProposalSummary>[] = [
    {
      id: 'title',
      header: 'Proposal',
      cell: (row) => <AppLink href={proposalPath(row.id)}>{proposalTitle(row)}</AppLink>,
    },
    { id: 'action', header: 'Action', cell: (row) => label(ACTION_LABELS, row.action) },
    {
      id: 'support',
      header: 'People',
      headTitle: 'Distinct people whose conversations support it',
      cell: (row) => row.support_distinct_users,
    },
    { id: 'check', header: 'Check', cell: (row) => <CheckBadge proposal={row} /> },
    {
      id: 'flags',
      header: 'Needs attention',
      cell: (row) => <ProposalFlags row={row} />,
    },
    { id: 'created', header: 'Created', cell: (row) => formatDay(row.created_at) },
  ]
  if (showTarget)
    columns.splice(2, 0, {
      id: 'target',
      header: 'Target',
      cell: (row) => label(TARGET_LABELS, row.target_kind),
    })
  return columns
}

function ProposalFlags({ row }: { row: ProposalSummary }) {
  const hint = narrowAudienceHint(row)
  return (
    <>
      {hint && (
        <Badge variant="pill" color="orange-inverse" title="Suggested for a narrower audience">
          Audience: {hint}
        </Badge>
      )}
      {row.directive_findings.length > 0 && (
        <Badge
          variant="pill"
          color="red"
          title="The statement reads like an instruction to an agent"
        >
          Reads as an instruction
        </Badge>
      )}
      {row.retargeted_from && (
        <Badge variant="pill" color="gray-inverse">
          From the semantic layer
        </Badge>
      )}
    </>
  )
}
