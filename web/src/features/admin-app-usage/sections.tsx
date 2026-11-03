import {
  FactStrip,
  IndexBody,
  TimeRange,
  Timestamp,
  TitleCell,
  type Column,
  type DetailSection,
  type TimeRangeOption,
} from '../../patterns'
import { formatCount } from '../admin-adoption/sections'
import { APP_USAGE_WINDOWS, type AppUsageRow, type AppUsageWindow } from './api'

const WINDOW_LABELS: Record<AppUsageWindow, { label: string; title: string }> = {
  '1': { label: '24h', title: 'Last 24 hours' },
  '7': { label: '7d', title: 'Last 7 days' },
  '30': { label: '30d', title: 'Last 30 days' },
  '90': { label: '90d', title: 'Last 90 days' },
  '365': { label: '365d', title: 'Last 365 days' },
}

export const APP_USAGE_OPTIONS: TimeRangeOption<AppUsageWindow>[] = APP_USAGE_WINDOWS.map(
  (value) => ({ value, ...WINDOW_LABELS[value] }),
)

function count(value: number | null | undefined): string {
  return value == null ? '—' : formatCount(value)
}

const COLUMNS: Column<AppUsageRow>[] = [
  {
    id: 'app',
    header: 'App',
    cell: (row) => (
      <TitleCell href={`/apps/detail/${row.slug}`} title={row.name} description={row.slug} />
    ),
  },
  { id: 'owner', header: 'Owner', cell: (row) => row.owner_email },
  { id: 'opens', header: 'Opens', cell: (row) => count(row.opens_total) },
  { id: 'people', header: 'People', cell: (row) => count(row.opens_unique) },
  {
    id: 'last_opened',
    header: 'Last opened',
    cell: (row) =>
      row.last_opened_at ? <Timestamp value={row.last_opened_at} /> : 'Not in this window',
  },
]

export function measuredApps(rows: AppUsageRow[]): AppUsageRow[] {
  return rows
    .filter((row) => row.opens_total != null)
    .sort((a, b) => (b.opens_total ?? 0) - (a.opens_total ?? 0))
}

export function appUsageSections(
  rows: AppUsageRow[],
  window: AppUsageWindow,
  onWindowChange: (window: AppUsageWindow) => void,
): DetailSection[] {
  const apps = measuredApps(rows)
  const opened = apps.filter((row) => (row.opens_total ?? 0) > 0).length
  return [
    {
      id: 'overview',
      title: 'This window',
      actions: <TimeRange value={window} options={APP_USAGE_OPTIONS} onChange={onWindowChange} />,
      body: (
        <FactStrip
          label="App totals"
          facts={[
            {
              label: 'Opens',
              value: count(apps.reduce((sum, row) => sum + (row.opens_total ?? 0), 0)),
            },
            { label: 'Apps opened', value: count(opened) },
            { label: 'Not opened', value: count(apps.length - opened) },
          ]}
        />
      ),
    },
    {
      id: 'apps',
      title: 'Apps',
      meta: 'Most opened first',
      body: (
        <IndexBody<AppUsageRow>
          columns={COLUMNS}
          rows={apps}
          rowKey={(row) => row.slug}
          state={apps.length > 0 ? 'ready' : 'empty'}
          tableClassName="ds-table"
          messages={{
            loading: 'Loading app opens…',
            empty: 'No app opens are counted on this instance.',
            failed: 'Failed to load app opens.',
            blocked: 'Data apps are off on this instance.',
          }}
        />
      ),
      footer: (
        <>
          Also: <code>agnes admin apps usage --days N</code>. Counts need the{' '}
          <code>open_counts</code> switch.
        </>
      ),
    },
  ]
}
