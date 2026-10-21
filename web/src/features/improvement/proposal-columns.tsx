import { Badge } from '@keboola/design'
import { TitleCell, Timestamp, type Column, type Facet } from '../../patterns'
import { DomainCell } from './DomainCell'
import { checkState } from './check-state'
import { CheckMark } from './CheckMark'
import { ACTION_LABELS, domainLabel, label, proposalChange, TARGET_LABELS, whyText } from './format'
import { NextStepCell } from './NextStepCell'
import { ReachCell } from './ReachCell'
import type { Domain, ProposalSummary } from './types'

export type ProposalView = 'waiting' | 'applied' | 'rejected'

export const PROPOSAL_VIEWS: readonly { id: ProposalView; label: string }[] = [
  { id: 'waiting', label: 'Waiting' },
  { id: 'applied', label: 'Applied' },
  { id: 'rejected', label: 'Rejected' },
]

export function proposalTitle(row: ProposalSummary): string {
  return row.semantic ? row.semantic.address || row.title : row.title
}

export function proposalStatement(row: ProposalSummary): string {
  return row.semantic ? row.semantic.new_text : row.statement
}

export function proposalSearchText(row: ProposalSummary): string[] {
  return [row.title, row.statement, row.subject, row.semantic?.new_text ?? '']
}

export function proposalFacets(domains: Domain[], showTarget: boolean): Facet<ProposalSummary>[] {
  const facets: Facet<ProposalSummary>[] = [
    {
      key: 'action',
      label: 'Action',
      values: (row) => [label(ACTION_LABELS, row.action)],
    },
    {
      key: 'check',
      label: 'Check',
      values: (row) => [checkState(row).label],
    },
    {
      key: 'domain',
      label: 'Domain',
      multi: true,
      values: (row) => row.domain_ids.map((id) => domainLabel(domains, id)),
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

const TOPIC_COLUMN: Column<ProposalSummary> = {
  id: 'topic',
  header: 'Conversation Topic',
  headTitle: 'The Conversation Topic most of the evidence conversations sit in',
  compact: 'hide',
  cell: (row) => row.topic?.topic_name ?? row.skill?.topic_name ?? '–',
}

export function proposalColumns(
  showTarget: boolean,
  domains: Domain[],
  linkFor: (row: ProposalSummary) => string,
  showTopic = false,
): Column<ProposalSummary>[] {
  const columns: Column<ProposalSummary>[] = [
    {
      id: 'title',
      header: 'Proposal',
      cell: (row) => (
        <TitleCell
          href={linkFor(row)}
          title={proposalTitle(row)}
          badge={
            <Badge variant="pill" color="blue">
              {proposalChange(row, showTarget)}
            </Badge>
          }
          description={proposalStatement(row)}
        />
      ),
    },
    { id: 'why', header: 'Why', cell: (row) => whyText(row) },
    {
      id: 'reaches',
      header: 'Reaches',
      cell: (row) =>
        row.skill ? (
          'Not applied yet'
        ) : (
          <ReachCell shared={row.shared_with} domains={domains} showReason={false} />
        ),
    },
    {
      id: 'domain',
      header: 'Domain',
      compact: 'hide',
      cell: (row) => (
        <DomainCell
          domainIds={row.domain_ids}
          unsharedIds={row.shared_with.unshared_domains}
          domains={domains}
        />
      ),
    },
    {
      id: 'check',
      header: 'Check',
      cell: (row) => (row.skill ? '–' : <CheckMark proposal={row} withReason />),
    },
    {
      id: 'next',
      header: 'Next step',
      cell: (row) => <NextStepCell proposal={row} domains={domains} />,
    },
    { id: 'created', header: 'Created', cell: (row) => <Timestamp value={row.created_at} /> },
  ]
  if (showTopic) columns.splice(2, 0, TOPIC_COLUMN)
  return columns
}
