import { Timestamp, type Column } from '../../patterns'
import { errorText, factsText, fmtCost, fmtNum, fmtRate, phaseText, tokenTotals } from './format'
import type { ExtensionRow, FleetRow, ReasonRow } from './types'
import { StatusMark } from '../../patterns/StatusMark'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import { formatBytes } from '../../patterns/numberFormat'

const OUTCOME_TONE: Record<string, StatusTone> = {
  done: 'ready',
  running: 'running',
  stalled: 'stuck',
  interrupted: 'needs-you',
  failed: 'failed',
}

function outcomeTone(outcome: string | null | undefined): StatusTone {
  return (outcome && OUTCOME_TONE[outcome]) || 'draft'
}

export function fleetSearchText(row: FleetRow): string[] {
  return [row.connection_name || '', row.connection_id, row.run?.outcome || '']
}

export const FLEET_COLUMNS: Column<FleetRow>[] = [
  {
    id: 'connection',
    header: 'Connection',
    cell: (row) => <strong>{row.connection_name || row.connection_id}</strong>,
  },
  {
    id: 'status',
    header: 'Status',
    cell: (row) =>
      row.run ? (
        <>
          <StatusMark
            tone={outcomeTone(row.run.outcome)}
            label={sentenceWord(row.run.outcome || row.run.stored_status || 'unknown')}
            quiet
          />
          {row.stuck ? ' stuck?' : ''}
        </>
      ) : (
        <StatusMark tone="scheduled" label="Never run" quiet />
      ),
  },
  {
    id: 'phase',
    header: 'Phase',
    cell: (row) => (row.run ? `${phaseText(row.run)} · ${row.run.mode}` : '—'),
  },
  {
    id: 'files',
    header: 'Files',
    cell: (row) =>
      row.run ? (
        <span className="tw:whitespace-nowrap">
          {`${fmtNum(row.run.files_done)} / ${fmtNum(row.run.files_seen)}`}
          {row.run.filtered_by_age ? (
            <>
              <br />
              {`${fmtNum(row.run.filtered_by_age)} filtered by age`}
            </>
          ) : null}
        </span>
      ) : (
        '—'
      ),
  },
  { id: 'rate', header: 'Files/min', cell: (row) => fmtRate(row.files_per_min) },
  { id: 'facts', header: 'Facts', cell: (row) => factsText(row.facts) },
  {
    id: 'tokens',
    header: 'Tokens in / out',
    cell: (row) => tokenTotals(row.token_totals),
  },
  {
    id: 'cost',
    header: 'Est. cost',
    cell: (row) => (
      <>
        {fmtCost(row.estimated_cost_usd, row.cost_status)}
        {row.cost_shared && row.cost_shared_with?.length
          ? ` (shared with ${row.cost_shared_with.join(', ')})`
          : ''}
      </>
    ),
  },
  {
    id: 'checkpoint',
    header: 'Checkpoint',
    cell: (row) => <Timestamp value={row.run?.checkpoint_at} />,
  },
  {
    id: 'next',
    header: 'Next run',
    cell: (row) =>
      row.next_run_at ? <Timestamp value={row.next_run_at} mode="absolute" /> : 'not scheduled',
  },
  { id: 'error', header: 'Notes', cell: (row) => errorText(row.run) || '—' },
]

export function extensionSearchText(row: ExtensionRow): string[] {
  return [row.extension]
}

export function reasonSearchText(row: ReasonRow): string[] {
  return [row.reason, ...Object.keys(row.by_extension)]
}

function bucket(value: { count: number; bytes: number }): string {
  return value.count ? `${fmtNum(value.count)} (${formatBytes(value.bytes)})` : '—'
}

export const EXTENSION_COLUMNS: Column<ExtensionRow>[] = [
  { id: 'ext', header: 'Type', cell: (row) => <strong>{row.extension || '(none)'}</strong> },
  { id: 'indexed', header: 'Indexed', cell: (row) => bucket(row.indexed) },
  { id: 'rejected', header: 'Rejected', cell: (row) => bucket(row.rejected) },
  { id: 'processing', header: 'Processing', cell: (row) => bucket(row.processing) },
  { id: 'pending', header: 'Pending', cell: (row) => bucket(row.pending) },
  { id: 'review', header: 'Needs review', cell: (row) => bucket(row.needs_review) },
  { id: 'failed', header: 'Failed', cell: (row) => fmtNum(row.failed) },
  { id: 'empty', header: 'Empty text', cell: (row) => fmtNum(row.empty_text) },
]

export const REASON_COLUMNS: Column<ReasonRow>[] = [
  { id: 'reason', header: 'Reason', cell: (row) => row.reason },
  { id: 'count', header: 'Files', cell: (row) => fmtNum(row.count) },
  {
    id: 'ext',
    header: 'By type',
    cell: (row) =>
      Object.entries(row.by_extension)
        .map(([ext, count]) => `${ext || '(none)'} ${fmtNum(count)}`)
        .join(', ') || '—',
  },
]
