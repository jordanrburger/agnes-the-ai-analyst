import { StatusMark, Timestamp, type Column } from '../../patterns'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import type {
  FeedbackItem,
  Finding,
  Mute,
  UnreadableTable,
} from './types'

export const FINDING_COLUMNS: Column<Finding>[] = [
  {
    id: 'check',
    header: 'Check',
    cell: (row) => (
      <>
        {row.check} {row.muted ? <StatusMark tone="paused" label="Muted" quiet /> : null}
      </>
    ),
  },
  { id: 'subject', header: 'Subject', cell: (row) => row.subject },
  { id: 'detail', header: 'Detail', cell: (row) => row.detail },
]

export function findingSearchText(row: Finding): string[] {
  return [row.check, row.subject, row.detail]
}

export function unreadableReason(row: UnreadableTable): string {
  return row.package
    ? `Its Data Package “${row.package.name}” is not granted to the drafter`
    : 'It is in no Data Package'
}

export const UNREADABLE_COLUMNS: Column<UnreadableTable>[] = [
  {
    id: 'table',
    header: 'Table',
    cell: (row) => (
      <>
        {row.name} {row.name !== row.table_id ? <code>{row.table_id}</code> : null}
      </>
    ),
  },
  { id: 'reason', header: 'Why the sweep skips it', cell: unreadableReason },
]

export function unreadableSearchText(row: UnreadableTable): string[] {
  return [row.name, row.table_id, row.package?.name ?? '']
}

export const MUTE_COLUMNS: Column<Mute>[] = [
  { id: 'scope', header: 'Scope', cell: (row) => <code>{row.scope}</code> },
  {
    id: 'by',
    header: 'Muted by',
    cell: (row) => (
      <>
        {row.muted_by}
        {row.muted_at ? (
          <>
            {' '}
            <Timestamp value={row.muted_at} />
          </>
        ) : null}
      </>
    ),
  },
  { id: 'reason', header: 'Reason', cell: (row) => row.reason || '—' },
  {
    id: 'until',
    header: 'Until',
    cell: (row) => (row.expires_at ? <Timestamp value={row.expires_at} /> : 'Indefinitely'),
  },
]

export function muteSearchText(row: Mute): string[] {
  return [row.scope, row.muted_by, row.reason ?? '']
}

function feedbackStatus(status: string): { tone: StatusTone; label: string } {
  if (status === 'open') return { tone: 'needs-you', label: 'Open' }
  if (status === 'resolved') return { tone: 'ready', label: 'Resolved' }
  return { tone: 'draft', label: sentenceWord(status || 'unknown') }
}

export const FEEDBACK_COLUMNS: Column<FeedbackItem>[] = [
  {
    id: 'filed',
    header: 'Filed',
    cell: (row) => (row.created_at ? <Timestamp value={row.created_at} /> : '—'),
  },
  { id: 'by', header: 'By', cell: (row) => row.created_by || '—' },
  {
    id: 'question',
    header: 'Question',
    cell: (row) => (
      <>
        {row.question || <em>(no question recorded)</em>}
        {row.metric_id ? (
          <>
            <br />
            <small>
              Metric: <code>{row.metric_id}</code>
            </small>
          </>
        ) : null}
        {row.comment ? (
          <>
            <br />
            <small>{row.comment}</small>
          </>
        ) : null}
        {row.sql ? (
          <>
            <br />
            <code>{row.sql}</code>
          </>
        ) : null}
      </>
    ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: (row) => (
      <span className="tw:flex tw:flex-col tw:items-start">
        <StatusMark {...feedbackStatus(row.status)} quiet />
        {row.resolved_at ? (
          <small>
            {row.resolved_by || 'Resolved'} <Timestamp value={row.resolved_at} />
          </small>
        ) : null}
        {row.resolution_note ? <small>{row.resolution_note}</small> : null}
      </span>
    ),
  },
]

export function feedbackSearchText(row: FeedbackItem): string[] {
  return [row.question ?? '', row.comment ?? '', row.metric_id ?? '', row.created_by ?? '']
}
