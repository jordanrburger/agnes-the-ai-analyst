import {
  KpiTiles,
  TimeRange,
  Timestamp,
  TitleCell,
  type Column,
  type Facet,
  type TimeRangeOption,
} from '../../patterns'
import { formatCount } from '../admin-adoption/sections'
import { APP_USAGE_WINDOWS, type AppUsageRow, type AppUsageWindow } from './api'
import { appDetailPage } from '../data-app-detail/paths'

const WINDOW_LABELS: Record<AppUsageWindow, { label: string; title: string }> = {
  '1': { label: 'Today', title: 'Today, since midnight UTC' },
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

export const APP_USAGE_COLUMNS: Column<AppUsageRow>[] = [
  {
    id: 'app',
    header: 'App',
    cell: (row) => (
      <TitleCell href={appDetailPage(row.slug, true)} title={row.name} description={row.slug} />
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

export const ORDERINGS = [
  { value: 'opens', label: 'Most opens' },
  { value: 'people', label: 'Most people' },
  { value: 'recent', label: 'Recently opened' },
  { value: 'name', label: 'Name' },
]

export const DEFAULT_ORDERING = 'opens'

export function measuredApps(rows: AppUsageRow[]): AppUsageRow[] {
  return rows.filter((row) => row.opens_total != null)
}

export function sortApps(rows: AppUsageRow[], ordering: string): AppUsageRow[] {
  const by = (row: AppUsageRow) => {
    if (ordering === 'people') return row.opens_unique ?? 0
    if (ordering === 'recent') return row.last_opened_at ? Date.parse(row.last_opened_at) : 0
    return row.opens_total ?? 0
  }
  return [...rows].sort((a, b) =>
    ordering === 'name'
      ? a.name.localeCompare(b.name)
      : by(b) - by(a) || a.name.localeCompare(b.name),
  )
}

export const OPENED_FACET_VALUES = { opened: 'Opened', unopened: 'Not opened' } as const

export function appUsageFacets(rows: AppUsageRow[]): Facet<AppUsageRow>[] {
  return [
    {
      key: 'owner',
      label: 'Owner',
      values: (row) => [row.owner_email],
      options: [...new Set(rows.map((row) => row.owner_email))],
    },
    {
      key: 'opened',
      label: 'Opens',
      single: true,
      options: [OPENED_FACET_VALUES.opened, OPENED_FACET_VALUES.unopened],
      values: (row) => [
        (row.opens_total ?? 0) > 0 ? OPENED_FACET_VALUES.opened : OPENED_FACET_VALUES.unopened,
      ],
    },
  ]
}

export function AppUsageIntro({
  rows,
  window,
  onWindowChange,
}: {
  rows: AppUsageRow[]
  window: AppUsageWindow
  onWindowChange: (window: AppUsageWindow) => void
}) {
  const apps = measuredApps(rows)
  const opened = apps.filter((row) => (row.opens_total ?? 0) > 0).length
  return (
    <>
      <div className="tw:mb-3 tw:flex tw:items-center tw:justify-between tw:gap-3">
        <h2 className="tw:m-0 tw:text-xl tw:font-semibold">This window</h2>
        <TimeRange value={window} options={APP_USAGE_OPTIONS} onChange={onWindowChange} />
      </div>
      <KpiTiles
        label="App totals"
        columns={3}
        tiles={[
          {
            label: 'Opens',
            value: count(apps.reduce((sum, row) => sum + (row.opens_total ?? 0), 0)),
          },
          { label: 'Apps opened', value: count(opened) },
          { label: 'Not opened', value: count(apps.length - opened) },
        ]}
      />
    </>
  )
}
