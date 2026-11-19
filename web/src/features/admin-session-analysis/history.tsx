import { Badge, Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { placeErrors } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  Chart,
  DialogShell,
  IndexBody,
  KpiTiles,
  ListSearch,
  QUICK_FILTER_THRESHOLD,
  matchesAllTerms,
  ResourceName,
  StateView,
  TimeRange,
  Timestamp,
  formatAbsolute,
  type Column,
  type TimeRangeOption,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import {
  TREND_RANGES,
  snapshotExportHref,
  type History,
  type SessionAnalysisApi,
  type SnapshotComparison,
  type SnapshotCounts,
  type SnapshotSummary,
  type ThemeChange,
  type TrendRange,
} from './api'
import { fmtN, pct, rateCounts, rateValue } from './format'

const RANGE_LABELS: Record<TrendRange, string> = {
  '4w': '4 weeks',
  '3m': '3 months',
  launch: 'Since launch',
  all: 'All',
}

const RANGE_TITLES: Record<TrendRange, string> = {
  '4w': 'The last four weeks',
  '3m': 'The last 13 weeks',
  launch: 'Since the launch date',
  all: 'Since the first analysed conversation',
}

const RANGE_OPTIONS: TimeRangeOption<TrendRange>[] = TREND_RANGES.map((range) => ({
  value: range,
  label: RANGE_LABELS[range],
  title: RANGE_TITLES[range],
}))

export function trendHeader(range: TrendRange): string {
  return range === '4w'
    ? '4-week trend'
    : range === '3m'
      ? '13-week trend'
      : `Trend, ${RANGE_LABELS[range].toLowerCase()}`
}

export function HistoryRange({
  value,
  onChange,
}: {
  value: TrendRange
  onChange: (range: TrendRange) => void
}) {
  return <TimeRange label="Range" value={value} options={RANGE_OPTIONS} onChange={onChange} />
}

export const HISTORY_KEY = ['admin-session-analysis', 'history'] as const
export const SNAPSHOTS_KEY = ['admin-session-analysis', 'snapshots'] as const

export function useHistory(client: SessionAnalysisApi, range: TrendRange, enabled: boolean) {
  return useQuery({
    queryKey: [...HISTORY_KEY, range],
    queryFn: () => client.history(range),
    enabled,
  })
}

function launchText(history: History): string {
  const { date, source } = history.launch
  if (!date) return 'No analysed conversations yet'
  const day = formatAbsolute(date, { dateOnly: true })
  return source === 'admin_set' ? `Launched ${day}, set by an admin` : `First conversation ${day}`
}

export function historyMeta(history: History | undefined, range: TrendRange): string {
  const base = `${RANGE_TITLES[range]} · per week`
  return history ? `${base} · ${launchText(history)}` : base
}

function TryAgain({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="secondary" onClick={onClick}>
      Try again
    </Button>
  )
}

export function HistoryBody({ query }: { query: ReturnType<typeof useHistory> }) {
  if (query.isPending) return <StateView state="loading" message="Loading the success history…" />
  if (query.isError)
    return (
      <StateView
        state="failed"
        message="Could not load the success history."
        action={<TryAgain onClick={() => void query.refetch()} />}
      />
    )
  const history = query.data
  const small = history.weeks.filter((week) => week.small_sample).length
  const data = history.weeks.map((week) => ({
    week: formatAbsolute(week.since.slice(0, 10), { dateOnly: true }),
    conversations: week.conversations,
    ...(week.small_sample ? {} : { rate: pct(week.succeeded, week.conversations) }),
  }))
  const { totals } = history
  return (
    <>
      <KpiTiles
        label="Success over time"
        columns={3}
        tiles={[
          {
            label: 'Conversations',
            value: fmtN(totals.conversations),
            footnote: `over ${pluralize(history.weeks.length, 'week', 'weeks')}`,
            spark: { data, xKey: 'week', dataKey: 'conversations', name: 'Conversations' },
          },
          { label: 'People', value: fmtN(totals.people), footnote: 'who had at least one' },
          {
            label: 'Success rate',
            value: rateValue(totals.succeeded, totals.conversations),
            footnote: small
              ? `${rateCounts(totals.succeeded, totals.conversations)} · ${pluralize(small, 'week', 'weeks')} under ${history.min_rate_count} conversations left out of the line`
              : rateCounts(totals.succeeded, totals.conversations),
          },
        ]}
      />
      <Chart
        kind="line"
        label="Weekly success rate"
        data={data}
        xKey="week"
        series={[{ dataKey: 'rate', name: 'Success rate' }]}
        valueFormatter={(value) => `${value}%`}
        empty="No conversations in this range."
      />
    </>
  )
}

export function useSnapshots(client: SessionAnalysisApi, enabled: boolean) {
  return useQuery({
    queryKey: SNAPSHOTS_KEY,
    queryFn: () => client.snapshots(),
    enabled,
    retry: (failures, error) =>
      !(error instanceof ApiError && error.status === 404) && failures < 1,
  })
}

export function snapshotsOff(query: ReturnType<typeof useSnapshots>): boolean {
  return (
    !query.isEnabled ||
    (query.error instanceof ApiError && (query.error.status === 404 || query.error.status === 501))
  )
}

function asOfDay(value: string): string {
  return formatAbsolute(value.slice(0, 10), { dateOnly: true })
}

function snapshotName(row: SnapshotSummary): string {
  return row.label || `Snapshot of ${asOfDay(row.as_of)}`
}

function exportItems(row: SnapshotSummary) {
  return [
    { label: 'Export as Markdown', href: snapshotExportHref(row.id, 'markdown') },
    { label: 'Export as CSV', href: snapshotExportHref(row.id, 'csv') },
  ]
}

const SNAPSHOT_COLUMNS: Column<SnapshotSummary>[] = [
  {
    id: 'name',
    header: 'Snapshot',
    cell: (row) => (
      <ResourceName
        title={snapshotName(row)}
        meta={
          row.backdated
            ? `As of ${asOfDay(row.as_of)} · Themes of ${formatAbsolute(row.taken_at, { dateOnly: true })}`
            : `As of ${asOfDay(row.as_of)}`
        }
      />
    ),
  },
  { id: 'taken', header: 'Taken', cell: (row) => <Timestamp value={row.taken_at} /> },
  {
    id: 'backdated',
    header: 'Themes',
    headTitle:
      'A back-dated snapshot counts older conversations under the Themes of the day it was taken.',
    cell: (row) =>
      row.backdated ? (
        <Badge variant="pill" color="amber-inverse">
          Back-dated
        </Badge>
      ) : (
        'Of that day'
      ),
  },
]

function snapshotSearchText(row: SnapshotSummary): string {
  return [snapshotName(row), asOfDay(row.as_of), row.as_of.slice(0, 10)].join(' ')
}

export function SnapshotFind({
  snapshots,
  term,
  onChange,
}: {
  snapshots: SnapshotSummary[]
  term: string
  onChange: (term: string) => void
}) {
  if (snapshots.length <= QUICK_FILTER_THRESHOLD) return null
  return (
    <ListSearch
      count={snapshots.length}
      noun={{ one: 'snapshot', other: 'snapshots' }}
      value={term}
      onChange={onChange}
    />
  )
}

export function SnapshotsBody({
  query,
  term,
  onClear,
}: {
  query: ReturnType<typeof useSnapshots>
  term: string
  onClear: () => void
}) {
  const all = query.data ?? []
  const rows = all.filter((row) => matchesAllTerms(snapshotSearchText(row), term))
  return (
    <IndexBody<SnapshotSummary>
      columns={SNAPSHOT_COLUMNS}
      rows={rows}
      rowKey={(row) => row.id}
      state={
        query.isPending
          ? 'loading'
          : query.isError
            ? 'failed'
            : all.length === 0
              ? 'empty'
              : rows.length === 0
                ? 'nothing_found'
                : 'ready'
      }
      tableClassName="ds-table"
      onClear={onClear}
      onRetry={() => void query.refetch()}
      messages={{
        loading: 'Loading snapshots…',
        empty:
          'No snapshots yet. Take one now, or back-date one to your launch, to compare adoption and success later.',
        failed: 'Could not load the snapshots.',
        nothingFound: 'No snapshots match.',
      }}
      rowActions={{
        label: (row) => `Actions for ${snapshotName(row)}`,
        menu: (row) => exportItems(row),
      }}
    />
  )
}

export function SnapshotActions({
  client,
  snapshots,
  term,
  onTerm,
}: {
  client: SessionAnalysisApi
  snapshots: SnapshotSummary[]
  term: string
  onTerm: (term: string) => void
}) {
  const [dialog, setDialog] = useState<'take' | 'compare' | null>(null)
  return (
    <>
      <Button
        variant="secondary"
        disabled={snapshots.length < 2}
        disabledReason={
          snapshots.length < 2 ? 'Take at least two snapshots to compare them.' : undefined
        }
        onClick={() => setDialog('compare')}
      >
        Compare…
      </Button>
      <Button variant="secondary" onClick={() => setDialog('take')}>
        Take snapshot
      </Button>
      {dialog === 'take' && <TakeDialog client={client} onClose={() => setDialog(null)} />}
      {dialog === 'compare' && (
        <CompareDialog
          client={client}
          snapshots={snapshots}
          term={term}
          onTerm={onTerm}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  )
}

function TakeDialog({ client, onClose }: { client: SessionAnalysisApi; onClose: () => void }) {
  const queryClient = useQueryClient()
  const labelId = useId()
  const dayId = useId()
  const [label, setLabel] = useState('')
  const [asOf, setAsOf] = useState('')
  const take = useMutation({
    mutationFn: () =>
      client.takeSnapshot({
        ...(label.trim() ? { label: label.trim() } : {}),
        ...(asOf ? { as_of: asOf } : {}),
      }),
    meta: { success: 'Snapshot saved.', errorShownInline: true },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: SNAPSHOTS_KEY })
      onClose()
    },
  })
  const server = placeErrors(take.error, { label: [], as_of: [] })
  return (
    <DialogShell
      open
      title="Take a snapshot"
      error={server.rest && `Could not save the snapshot: ${server.rest}`}
      body="Saves adoption (conversations and people) and success by Theme since the launch date and over the last four weeks, as counts only. Pick an earlier day to back-date it: older conversations are then counted under today's Themes, and the snapshot says so."
      dirty={Boolean(label || asOf)}
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={take.isPending}>
            Cancel
          </Button>
          <Button disabled={take.isPending} onClick={() => take.mutate()}>
            {take.isPending ? 'Saving…' : 'Save snapshot'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('label') ? 'error' : 'default'}>
        <Label htmlFor={labelId}>Name</Label>
        <TextInput
          id={labelId}
          value={label}
          maxLength={120}
          placeholder="Two months in"
          onValueChange={setLabel}
        />
        {server.at('label') && <FormGroup.Error role="alert">{server.at('label')}</FormGroup.Error>}
      </FormGroup>
      <FormGroup state={server.at('as_of') ? 'error' : 'default'}>
        <Label htmlFor={dayId}>As of (leave empty for now)</Label>
        <TextInput id={dayId} type="date" value={asOf} onValueChange={setAsOf} />
        {server.at('as_of') && <FormGroup.Error role="alert">{server.at('as_of')}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}

function counts(row: SnapshotCounts | null | undefined): string {
  if (!row) return '—'
  const rate = row.small_sample ? 'too few for a rate' : rateValue(row.succeeded, row.conversations)
  return `${fmtN(row.conversations)} · ${pluralize(row.people, 'person', 'people')} · ${rate}`
}

const CHANGE_WORDS: Record<ThemeChange['status'], string> = {
  new: 'New',
  gone: 'Gone',
  both: 'In both',
}

const CHANGE_COLUMNS: Column<ThemeChange>[] = [
  { id: 'theme', header: 'Theme', cell: (row) => row.name ?? 'Unnamed theme' },
  {
    id: 'status',
    header: 'Change',
    cell: (row) =>
      row.status === 'both' ? (
        CHANGE_WORDS.both
      ) : (
        <Badge variant="pill" color={row.status === 'new' ? 'green-inverse' : 'gray-inverse'}>
          {CHANGE_WORDS[row.status]}
        </Badge>
      ),
  },
  { id: 'before', header: 'Before', cell: (row) => counts(row.before) },
  { id: 'after', header: 'After', cell: (row) => counts(row.after) },
]

function ComparisonBody({ comparison }: { comparison: SnapshotComparison }) {
  const { adoption } = comparison
  return (
    <>
      <KpiTiles
        label="Adoption change"
        columns={3}
        tiles={[
          {
            label: 'Conversations',
            value: fmtN(adoption.after.conversations),
            footnote: `${adoption.conversations_change >= 0 ? '+' : ''}${fmtN(adoption.conversations_change)} since the earlier snapshot`,
          },
          {
            label: 'People',
            value: fmtN(adoption.after.people),
            footnote: `${adoption.people_change >= 0 ? '+' : ''}${fmtN(adoption.people_change)} since the earlier snapshot`,
          },
          {
            label: 'Success rate',
            value: rateValue(adoption.after.succeeded, adoption.after.conversations),
            footnote: `was ${rateValue(adoption.before.succeeded, adoption.before.conversations)}`,
          },
        ]}
      />
      <IndexBody<ThemeChange>
        columns={CHANGE_COLUMNS}
        rows={comparison.themes}
        rowKey={(row) => row.theme_id}
        state={comparison.themes.length ? 'ready' : 'empty'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading Themes…', empty: 'Neither snapshot has any Themes.' }}
      />
    </>
  )
}

function CompareDialog({
  client,
  snapshots,
  term,
  onTerm,
  onClose,
}: {
  client: SessionAnalysisApi
  snapshots: SnapshotSummary[]
  term: string
  onTerm: (term: string) => void
  onClose: () => void
}) {
  const ordered = [...snapshots].sort((a, b) => Date.parse(a.as_of) - Date.parse(b.as_of))
  const [before, setBefore] = useState(ordered[0]?.id ?? '')
  const [after, setAfter] = useState(ordered[ordered.length - 1]?.id ?? '')
  const comparison = useQuery({
    queryKey: [...SNAPSHOTS_KEY, 'compare', before, after],
    queryFn: () => client.compareSnapshots(before, after),
    enabled: Boolean(before && after),
  })
  const beforeId = useId()
  const afterId = useId()
  const items = ordered
    .filter(
      (row) =>
        row.id === before || row.id === after || matchesAllTerms(snapshotSearchText(row), term),
    )
    .map((row) => ({
      value: row.id,
      label: `${snapshotName(row)} · as of ${asOfDay(row.as_of)}${row.backdated ? ', back-dated' : ''}`,
    }))
  return (
    <DialogShell
      open
      size="wide"
      title="Compare snapshots"
      body="Themes are followed by identity, not name: one renamed in between stays one row under its later name, one merged into another or retired shows as Gone, and one split off or discovered since shows as New."
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <SnapshotFind snapshots={snapshots} term={term} onChange={onTerm} />
      <FormGroup>
        <Label htmlFor={beforeId}>Earlier snapshot</Label>
        <Select
          id={beforeId}
          items={items}
          value={before}
          onValueChange={(value) => setBefore(String(value ?? ''))}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={afterId}>Later snapshot</Label>
        <Select
          id={afterId}
          items={items}
          value={after}
          onValueChange={(value) => setAfter(String(value ?? ''))}
        />
      </FormGroup>
      {comparison.isPending ? (
        <StateView state="loading" message="Comparing…" />
      ) : comparison.isError ? (
        <StateView
          state="failed"
          message="Could not compare these snapshots."
          action={<TryAgain onClick={() => void comparison.refetch()} />}
        />
      ) : (
        <ComparisonBody comparison={comparison.data} />
      )}
    </DialogShell>
  )
}
