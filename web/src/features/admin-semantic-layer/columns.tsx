import { Badge, Button } from '@keboola/design'
import type { ComponentProps } from 'react'
import { Timestamp, type Column } from '../../patterns'
import type {
  CoverageCell,
  CoverageSource,
  FeedbackItem,
  Finding,
  Mute,
  PageContext,
} from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

const CELL_COLOR: Record<string, BadgeColor> = {
  ok: 'green',
  partial: 'amber-inverse',
  missing: 'red',
}

const CELL_LABEL: Record<string, string> = {
  ok: 'OK',
  partial: 'Partial',
  missing: 'Missing',
}

export function coverageColumns(
  context: PageContext | undefined,
  onOpen: (source: CoverageSource, domain: string, cell: CoverageCell) => void,
): Column<CoverageSource>[] {
  const domains = context?.domains ?? []
  return [
    {
      id: 'source',
      header: 'Source',
      cell: (row) => (
        <>
          <strong>{row.name || row.source_id}</strong> <small>{row.source_type}</small>
        </>
      ),
    },
    ...domains.map((domain): Column<CoverageSource> => ({
      id: domain.key,
      header: domain.label,
      cell: (row) => {
        const cell = row.domains[domain.key]
        if (!cell) return null
        return (
          <Button
            variant="inline"
            aria-label={`${domain.label} for ${row.name || row.source_id}: ${cell.status}`}
            onClick={() => onOpen(row, domain.label, cell)}
          >
            <Badge variant="pill" color={CELL_COLOR[cell.status] ?? 'gray-inverse'}>
              {CELL_LABEL[cell.status] ?? 'n/a'}
            </Badge>
          </Button>
        )
      },
    })),
  ]
}

export function coverageSearchText(row: CoverageSource): string[] {
  return [row.name, row.source_id, row.source_type]
}

export const FINDING_COLUMNS: Column<Finding>[] = [
  {
    id: 'check',
    header: 'Check',
    cell: (row) => (
      <>
        {row.check}{' '}
        {row.muted ? (
          <Badge variant="pill" color="gray-inverse">
            Muted
          </Badge>
        ) : null}
      </>
    ),
  },
  { id: 'subject', header: 'Subject', cell: (row) => row.subject },
  { id: 'detail', header: 'Detail', cell: (row) => row.detail },
]

export function findingSearchText(row: Finding): string[] {
  return [row.check, row.subject, row.detail]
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

const FEEDBACK_COLOR: Record<string, BadgeColor> = {
  open: 'amber-inverse',
  resolved: 'green',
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
      <>
        <Badge variant="pill" color={FEEDBACK_COLOR[row.status] ?? 'gray-inverse'}>
          {row.status}
        </Badge>
        {row.resolved_at ? (
          <>
            <br />
            <small>
              {row.resolved_by || 'Resolved'} <Timestamp value={row.resolved_at} />
            </small>
          </>
        ) : null}
        {row.resolution_note ? (
          <>
            <br />
            <small>{row.resolution_note}</small>
          </>
        ) : null}
      </>
    ),
  },
]

export function feedbackSearchText(row: FeedbackItem): string[] {
  return [row.question ?? '', row.comment ?? '', row.metric_id ?? '', row.created_by ?? '']
}
