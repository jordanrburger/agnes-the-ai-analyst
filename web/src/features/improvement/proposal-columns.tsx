import { Badge } from '@keboola/design'
import { InfoTip, TitleCell, Timestamp, type Column, type Facet } from '../../patterns'
import { AudienceHintNote } from './AudienceHintNote'
import { DomainCell } from './DomainCell'
import { checkState, skillChecked } from './check-state'
import { CheckMark } from './CheckMark'
import { ACTION_LABELS, domainLabel, label, proposalChange, TARGET_LABELS, whyText } from './format'
import { NextStepCell } from './NextStepCell'
import { ReachCell } from './ReachCell'
import { STATUS_GROUP_LABELS, statusGroup } from './review-status'
import { semanticTitle } from './semantic-title'
import { StatusCell } from './StatusCell'
import type { Domain, ProposalSummary } from './types'

export type ProposalView = 'waiting' | 'applied' | 'rejected'

export const PROPOSAL_VIEWS: readonly { id: ProposalView; label: string }[] = [
  { id: 'waiting', label: 'Waiting' },
  { id: 'applied', label: 'Applied' },
  { id: 'rejected', label: 'Rejected' },
]

export function proposalTitle(
  row: Pick<ProposalSummary, 'semantic' | 'title'>,
  readable = false,
): string {
  const address = row.semantic?.address
  if (!address) return row.title
  return (readable ? semanticTitle(address) : null) ?? address
}

export function proposalStatement(row: ProposalSummary): string {
  return row.semantic ? row.semantic.new_text : row.statement
}

export function proposalSearchText(row: ProposalSummary): string[] {
  return [row.title, row.statement, row.subject, row.semantic?.new_text ?? '']
}

const CHECK_FACET: Facet<ProposalSummary> = {
  key: 'check',
  label: 'Check',
  values: (row) => [checkState(row).label],
}

export const STATUS_FACET: Facet<ProposalSummary> = {
  key: 'status',
  label: 'Status',
  values: (row) => [STATUS_GROUP_LABELS[statusGroup(row)]],
}

export type StateFacet = 'check' | 'status' | 'none'

const STATE_FACETS: Record<StateFacet, Facet<ProposalSummary>[]> = {
  check: [CHECK_FACET],
  status: [STATUS_FACET],
  none: [],
}

export function proposalFacets(
  domains: Domain[],
  showTarget: boolean,
  state: StateFacet = 'check',
): Facet<ProposalSummary>[] {
  const facets: Facet<ProposalSummary>[] = [
    {
      key: 'action',
      label: 'Action',
      values: (row) => [label(ACTION_LABELS, row.action)],
    },
    ...STATE_FACETS[state],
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
  showHint = false,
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
            <Badge variant="pill" color="blue-inverse">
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
          <span className="tw:inline-flex tw:flex-col tw:gap-1">
            <ReachCell shared={row.shared_with} domains={domains} showReason={false} />
            {showHint && <AudienceHintNote proposal={row} />}
          </span>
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
      cell: (row) =>
        row.skill && !skillChecked(row) ? '–' : <CheckMark proposal={row} withReason />,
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

const titleColumn = (
  showTarget: boolean,
  linkFor: (row: ProposalSummary) => string,
): Column<ProposalSummary> => ({
  id: 'title',
  header: 'Proposal',
  cell: (row) => (
    <TitleCell
      href={linkFor(row)}
      title={proposalTitle(row, true)}
      badge={
        <Badge variant="pill" color="blue-inverse">
          {proposalChange(row, showTarget)}
        </Badge>
      }
      description={proposalStatement(row)}
    />
  ),
})

const reachesColumn = (domains: Domain[]): Column<ProposalSummary> => ({
  id: 'reaches',
  header: 'Reaches',
  cell: (row) => <ReachCell shared={row.shared_with} domains={domains} showReason={false} />,
})

export function waitingColumns(
  showTarget: boolean,
  domains: Domain[],
  linkFor: (row: ProposalSummary) => string,
  showTopic = false,
  showHint = false,
): Column<ProposalSummary>[] {
  const columns: Column<ProposalSummary>[] = [
    titleColumn(showTarget, linkFor),
    {
      id: 'status',
      header: 'Status',
      cell: (row) => <StatusCell proposal={row} domains={domains} />,
    },
    { id: 'why', header: 'Why', compact: 'hide', cell: (row) => whyText(row) },
    {
      id: 'reaches',
      header: 'Reaches',
      cell: (row) =>
        row.skill ? (
          'Not applied yet'
        ) : (
          <span className="tw:inline-flex tw:flex-col tw:gap-1">
            <ReachCell shared={row.shared_with} domains={domains} showReason={false} />
            {row.domain_ids.length > 0 && (
              <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
                <span className="tw:text-xs tw:text-muted-foreground">Domain</span>
                <DomainCell
                  domainIds={row.domain_ids}
                  unsharedIds={row.shared_with.unshared_domains}
                  domains={domains}
                />
              </span>
            )}
            {showHint && <AudienceHintNote proposal={row} />}
          </span>
        ),
    },
  ]
  if (showTopic) columns.splice(3, 0, TOPIC_COLUMN)
  return columns
}

const NOTE_PREVIEW = 80

const NoteCell = ({ note }: { note: string | null }) => {
  const text = note?.trim() ?? ''
  if (!text) return <>–</>
  if (text.length <= NOTE_PREVIEW) return <>{text}</>
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-2">
      <span>{`${text.slice(0, NOTE_PREVIEW).trimEnd()}…`}</span>
      <InfoTip label="Full note">{text}</InfoTip>
    </span>
  )
}

export function decidedColumns(
  showTarget: boolean,
  domains: Domain[],
  linkFor: (row: ProposalSummary) => string,
): Column<ProposalSummary>[] {
  return [
    titleColumn(showTarget, linkFor),
    { id: 'decided_by', header: 'Decided by', cell: (row) => row.decided_by_name || '–' },
    { id: 'decided', header: 'Decided', cell: (row) => <Timestamp value={row.decided_at} /> },
    { id: 'note', header: 'Note', cell: (row) => <NoteCell note={row.decision_note} /> },
    reachesColumn(domains),
  ]
}

export const decidedOrder = (a: ProposalSummary, b: ProposalSummary): number =>
  (b.decided_at ?? '').localeCompare(a.decided_at ?? '')
