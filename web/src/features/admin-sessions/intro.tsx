import {
  KpiTiles,
  LoadFailed,
  Note,
  StateView,
  TimeRange,
  type FailedQuery,
  type KpiTile,
} from '../../patterns'
import type { SessionKpis, SessionSearch, SessionsFilters } from './api'
import { WINDOWS, fmtCost, fmtDuration, fmtN, fmtTokens, narrative, searchNote } from './format'
import { formatPercent } from '../../patterns/numberFormat'

type WindowValue = (typeof WINDOWS)[number]['value']

function spark(k: SessionKpis, dataKey: 'sessions' | 'tool_errors' | 'cost_usd', name: string) {
  return {
    data: k.trend.points.map((p) => ({
      t: p.t,
      [dataKey]: dataKey === 'cost_usd' ? p[dataKey] : (p[dataKey] ?? 0),
    })),
    xKey: 't',
    dataKey,
    name,
  }
}

function costFootnote(k: SessionKpis): string {
  const parts = [`${fmtTokens(k.tokens_total)} tokens`]
  if (k.default_priced_sessions > 0)
    parts.push(`${fmtN(k.default_priced_sessions)} at fallback rate`)
  if (k.session_coverage === 'partial')
    parts.push(`${fmtN(k.measured_sessions)} of ${fmtN(k.sessions_total)} sessions measured`)
  return parts.join(' · ')
}

function tiles(k: SessionKpis): KpiTile[] {
  const errorShare = k.sessions_total ? (k.error_sessions / k.sessions_total) * 100 : 0
  return [
    { label: 'Sessions', value: fmtN(k.sessions_total), spark: spark(k, 'sessions', 'Sessions') },
    { label: 'Users', value: fmtN(k.distinct_users) },
    {
      label: 'Sessions w/ errors',
      value: fmtN(k.error_sessions),
      footnote: `${formatPercent(errorShare / 100, { digits: 1, fixed: true })} of sessions`,
    },
    {
      label: 'Tool error rate',
      value: `${formatPercent(k.tool_error_rate, { digits: 2, fixed: true })}`,
      footnote: `${fmtN(k.tool_errors_total)} of ${fmtN(k.tool_calls_total)} tool calls`,
      spark: spark(k, 'tool_errors', 'Tool errors'),
    },
    {
      label: 'Cost',
      value: k.session_coverage === 'none' ? '—' : fmtCost(k.cost_usd_total),
      footnote: costFootnote(k),
      spark: spark(k, 'cost_usd', 'Cost'),
    },
    {
      label: 'Session length p50',
      value: fmtDuration(k.duration_seconds.p50),
      footnote: `p95 ${fmtDuration(k.duration_seconds.p95)}`,
    },
  ]
}

export function SessionsIntro({
  filters,
  kpis,
  kpisFailed,
  search,
  onWindow,
}: {
  filters: SessionsFilters
  kpis: SessionKpis | undefined
  kpisFailed: FailedQuery | undefined
  search: SessionSearch | null
  onWindow: (minutes: number) => void
}) {
  const searching = search != null
  return (
    <>
      <p>
        All coding-agent and chat sessions across every user. Analysts can query their own via the{' '}
        <code>agnes_sessions</code> table (server-side, <code>agnes-usage</code> package). Open any
        row to read the full transcript; filter on Errors to surface sessions where tools failed.
      </p>
      <TimeRange<WindowValue>
        label="Window"
        value={String(filters.window) as WindowValue}
        options={WINDOWS}
        onChange={(v) => onWindow(Number(v))}
      />
      {kpisFailed ? (
        <LoadFailed what="the session totals" query={kpisFailed} />
      ) : kpis ? (
        <>
          <KpiTiles label="Session totals" tiles={tiles(kpis)} columns={3} />
          <p>{narrative(kpis, filters, searching)}</p>
          {kpis.failing_tools.length > 0 && (
            <Note tone="warn" heading="Failing tools">
              {kpis.failing_tools.map((t) => (
                <span key={t.tool_name} className="tw:block">
                  {t.tool_name} — {fmtN(t.errors)} of {fmtN(t.invocations)} ·{' '}
                  {formatPercent(t.rate, { digits: 1, fixed: true })}
                </span>
              ))}
            </Note>
          )}
        </>
      ) : (
        <StateView state="loading" message="Loading session totals…" />
      )}
      {search && (
        <Note tone={search.search.complete ? 'neutral' : 'warn'}>{searchNote(search)}</Note>
      )}
    </>
  )
}
