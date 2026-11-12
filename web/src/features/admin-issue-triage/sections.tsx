import { Fragment } from 'react'
import {
  AppLink,
  IndexBody,
  KpiTiles,
  Timestamp,
  TitleCell,
  type Column,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import type { TriageHealth, TriageReportRef, TriageResponderLoad } from './api'

const reportHref = (id: string) => `/admin/issues?report=${encodeURIComponent(id)}`

export function reportCell(id: string, number: number, title: string) {
  return <TitleCell href={reportHref(id)} title={`#${number} ${title}`} />
}

export function responderName(row: { name: string; kind?: string | null }): string {
  return row.kind === 'support_tracker' ? `${row.name} (support tracker)` : row.name
}

function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${Math.round(value * 100)}%`
}

function tiles(health: TriageHealth): KpiTile[] {
  const { rates } = health
  return [
    {
      label: 'Waiting for triage',
      value: String(health.waiting_count),
      footnote: 'reports with no responder yet',
    },
    {
      label: 'Unsure',
      value: percent(rates.unsure_rate),
      footnote: `${rates.unsure} of ${rates.triaged} triaged, sent to the coordinators`,
    },
    {
      label: 'Failed',
      value: percent(rates.failure_rate),
      footnote: `${rates.failed} of ${rates.triaged} triaged, sent to the coordinators`,
    },
    {
      label: 'Triaged',
      value: String(rates.triaged),
      footnote: `${rates.decided} given a responder outright`,
    },
  ]
}

const WAITING_COLUMNS: Column<TriageReportRef>[] = [
  {
    id: 'report',
    header: 'Report',
    cell: (row) => reportCell(row.id, row.number, row.title),
  },
  { id: 'filed', header: 'Filed', cell: (row) => <Timestamp value={row.created_at} /> },
]

function ReportLinks({ load }: { load: TriageResponderLoad }) {
  if (load.reports.length === 0) return <>—</>
  return (
    <>
      {load.reports.map((r, i) => (
        <Fragment key={r.id}>
          {i > 0 ? ', ' : ''}
          <AppLink href={reportHref(r.id)}>{'#' + r.number}</AppLink>
        </Fragment>
      ))}
      {load.open > load.reports.length ? ` and ${load.open - load.reports.length} more` : ''}
    </>
  )
}

const RESPONDER_COLUMNS: Column<TriageResponderLoad>[] = [
  {
    id: 'responder',
    header: 'Responder',
    cell: responderName,
  },
  { id: 'open', header: 'Open', cell: (row) => String(row.open) },
  {
    id: 'oldest',
    header: 'Oldest filed',
    cell: (row) => <Timestamp value={row.oldest_created_at} empty="—" />,
  },
  { id: 'reports', header: 'Oldest reports', cell: (row) => <ReportLinks load={row} /> },
]

export function triageSections(health: TriageHealth): DetailSection[] {
  return [
    {
      id: 'rates',
      title: 'How triage decided',
      meta: (
        <>
          Since <Timestamp value={health.since} mode="absolute" />: the last 7 days, or since the
          rubric was last saved.
        </>
      ),
      body: <KpiTiles label="Triage in the window" tiles={tiles(health)} columns={4} />,
      footer: (
        <>
          Also: <code>agnes admin issue triage-health</code>. The instance doctor warns when triage
          keeps being unsure or failing.
        </>
      ),
    },
    {
      id: 'waiting',
      title: 'Waiting for triage',
      meta:
        health.waiting_count > health.waiting.length
          ? `The oldest ${health.waiting.length} of ${health.waiting_count}.`
          : undefined,
      body: (
        <IndexBody<TriageReportRef>
          columns={WAITING_COLUMNS}
          rows={health.waiting}
          rowKey={(row) => row.id}
          state={health.waiting.length > 0 ? 'ready' : 'empty'}
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'No report waits for triage.' }}
        />
      ),
    },
    {
      id: 'responders',
      title: 'Open reports by responder',
      body: (
        <IndexBody<TriageResponderLoad>
          columns={RESPONDER_COLUMNS}
          rows={health.responders}
          rowKey={(row) => row.id}
          state={health.responders.length > 0 ? 'ready' : 'empty'}
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'The rubric names no responder.' }}
        />
      ),
    },
  ]
}
