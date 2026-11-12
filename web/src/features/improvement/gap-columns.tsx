import { Badge } from '@keboola/design'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { GAP_KIND_LABELS, gapDestination, label, WAITING_STATUSES } from './format'
import { proposalPath, QUESTIONS_PATH } from './paths'
import type { ProposalSummary, SourceGap } from './types'

export function openGaps(rows: ProposalSummary[] | undefined): ProposalSummary[] | undefined {
  return rows?.filter((row) => WAITING_STATUSES.includes(row.status))
}

export const CONVERSATION_GAP_COLUMNS: Column<ProposalSummary>[] = [
  {
    id: 'title',
    header: 'Gap',
    cell: (row) => <AppLink href={proposalPath(row.id)}>{row.title}</AppLink>,
  },
  { id: 'statement', header: 'What it says', cell: (row) => row.statement || '–' },
  { id: 'kind', header: 'Kind', cell: (row) => label(GAP_KIND_LABELS, row.gap_kind) },
  { id: 'goes', header: 'Went to', cell: (row) => gapDestination(row.routed_to) },
  { id: 'support', header: 'People', cell: (row) => row.support_distinct_users },
  { id: 'created', header: 'Found', cell: (row) => <Timestamp value={row.created_at} /> },
]

function questionHref(questionId: string): string {
  return `${QUESTIONS_PATH}?open=${encodeURIComponent(questionId)}`
}

export const ROUTED_GAP_COLUMNS: Column<SourceGap>[] = [
  {
    id: 'title',
    header: 'Gap',
    cell: (row) => (
      <>
        <AppLink href={proposalPath(row.gap_id)}>{row.title}</AppLink>
        {row.suggested_merges.length > 0 && (
          <>
            {' '}
            <Badge variant="pill" color="blue-inverse">
              {row.suggested_merges.length} similar
            </Badge>
          </>
        )}
      </>
    ),
  },
  { id: 'statement', header: 'What it says', compact: 'hide', cell: (row) => row.statement || '–' },
  { id: 'kind', header: 'Kind', cell: (row) => label(GAP_KIND_LABELS, row.gap_kind) },
  {
    id: 'domain',
    header: 'Domain',
    headTitle: 'The domain whose curators see the gap',
    cell: (row) =>
      row.domain ? (
        <>
          {row.domain.name}
          {row.domain_suggested && (
            <>
              {' '}
              <Badge
                variant="pill"
                color="gray-inverse"
                title="Suggested from the domain's wording; set it to confirm"
              >
                Suggested
              </Badge>
            </>
          )}
        </>
      ) : (
        'None'
      ),
  },
  {
    id: 'answers',
    header: 'Answers',
    headTitle: 'Open questions asked in the same conversations or worded alike',
    compact: 'hide',
    cell: (row) => {
      const [first] = row.linked_questions
      if (!first) return '–'
      const more = row.linked_questions.length - 1
      return (
        <>
          <AppLink href={questionHref(first.question_id)}>{first.subject}</AppLink>
          {more > 0 && ` and ${pluralize(more, 'more question')}`}
        </>
      )
    },
  },
  { id: 'people', header: 'People', cell: (row) => row.people },
  { id: 'conversations', header: 'Conversations', cell: (row) => row.conversations },
  { id: 'created', header: 'Found', cell: (row) => <Timestamp value={row.created_at} /> },
]
