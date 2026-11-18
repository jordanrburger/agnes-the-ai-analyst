import { Button } from '@keboola/design'
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useState } from 'react'
import { errorDetail } from '../../api/errors'
import {
  ChoiceList,
  ConfirmAction,
  DateRangeFilter,
  IndexBody,
  KpiTiles,
  LoadMore,
  Note,
  StateView,
  Timestamp,
  dayAfter,
  formatNumber,
  lastDays,
  parseDay,
  type Column,
  type DateRangeValue,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import { formatUsd } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import type {
  BackfillEstimate,
  BackfillWindow,
  HeldSession,
  Rating,
  SensitivityDecision,
  SensitivityReport,
  SessionAnalysisApi,
} from './api'
import { fmtN } from './format'
import type { PageContext } from './sections'

const DECISION_LABELS: Record<string, string> = {
  normal: 'Normal',
  restrict: 'Restricted',
  erase: 'Not saved',
  pending: 'Not checked yet',
}

type ChoiceValue = SensitivityDecision | 'score'

const OVERRIDE_CHOICES: { value: ChoiceValue; title: string; description: string }[] = [
  {
    value: 'normal',
    title: 'Release',
    description: 'Everyone who can open sessions sees it again.',
  },
  {
    value: 'restrict',
    title: 'Restrict',
    description: 'Only the owner and a super admin can read it.',
  },
  {
    value: 'erase',
    title: 'Do not save',
    description: 'It is erased after the hold period. This cannot be undone once it runs.',
  },
  {
    value: 'score',
    title: 'Use the score',
    description: 'Remove the override so the model’s decision applies again.',
  },
]

function availableChoices(row: HeldSession) {
  return OVERRIDE_CHOICES.filter(({ value }) => {
    if (value === 'score') return row.override_decision != null
    if (value === 'normal' && row.owner_restricted) return false
    if (value === 'erase' && !row.user_id) return false
    return value !== effectiveDecision(row)
  })
}

export function sensitivityTiles(report: SensitivityReport): KpiTile[] {
  return [
    {
      label: 'Restricted',
      value: fmtN(report.counts.restrict ?? 0),
      footnote: 'Visible only to the owner and a super admin',
    },
    {
      label: 'Not saved',
      value: fmtN(report.counts.erase ?? 0),
      footnote: `${fmtN(report.purged)} already erased`,
    },
    {
      label: 'Overridden',
      value: fmtN(report.overridden),
      footnote: 'A super admin changed the decision',
    },
    {
      label: 'Not classified yet',
      value: fmtN(report.unclassified),
      footnote: 'Waiting for the next analysis run',
    },
  ]
}

export function effectiveDecision(row: HeldSession): string {
  const decided = row.override_decision ?? row.decision
  return row.owner_restricted && decided === 'normal' ? 'restrict' : decided
}

export function scoreText(categories: Record<string, { score?: unknown }> | undefined): string {
  const entries = Object.entries(categories ?? {})
  if (entries.length === 0) return '—'
  return entries
    .map(([name, rating]) =>
      rating.score == null
        ? `${name} —`
        : `${name} ${formatNumber(Number(rating.score), { digits: 2 })}`,
    )
    .join(' · ')
}

function scoreSummary(row: HeldSession): string {
  return scoreText(row.categories)
}

interface Pending {
  row: HeldSession
  choice: ChoiceValue
}

function heldColumns(
  onPick: (row: HeldSession) => void,
  canOverride: boolean,
): Column<HeldSession>[] {
  const columns: Column<HeldSession>[] = [
    {
      id: 'session',
      header: 'Session',
      cell: (row) => (
        <span className="tw:flex tw:flex-col">
          <span>{row.thread_id}</span>
          <small className="tw:text-muted-foreground">{row.user_id ?? 'no owner'}</small>
        </span>
      ),
    },
    {
      id: 'decision',
      header: 'Decision',
      cell: (row) => (
        <span className="tw:flex tw:flex-col">
          <span>{DECISION_LABELS[effectiveDecision(row)] ?? effectiveDecision(row)}</span>
          {row.override_decision && (
            <small className="tw:text-muted-foreground">
              {`overridden from ${DECISION_LABELS[row.decision] ?? row.decision}`}
            </small>
          )}
          {row.owner_restricted && (
            <small className="tw:text-muted-foreground">restricted by its owner</small>
          )}
          {row.purged_at && <small className="tw:text-muted-foreground">erased</small>}
        </span>
      ),
    },
    { id: 'scores', header: 'Scores', cell: scoreSummary },
    {
      id: 'classified',
      header: 'Classified',
      cell: (row) => (row.classified_at ? <Timestamp value={row.classified_at} /> : '—'),
    },
  ]
  if (!canOverride) return columns
  return [
    ...columns,
    {
      id: 'override',
      header: '',
      cell: (row) =>
        row.purged_at ? null : (
          <Button type="button" variant="secondary" size="small" onClick={() => onPick(row)}>
            Change decision
          </Button>
        ),
    },
  ]
}

function HeldTable({ client, report }: { client: SessionAnalysisApi; report: SensitivityReport }) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<Pending | null>(null)
  const override = useMutation({
    mutationFn: ({ row, choice }: Pending) =>
      client.overrideSensitivity(row.source, row.thread_id, choice === 'score' ? null : choice),
    onSuccess: () => {
      toast.success('Decision saved.')
      setPending(null)
      void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
    },
    onError: (error) => toast.error(`Could not save the decision: ${errorDetail(error)}`),
  })
  return (
    <>
      <IndexBody<HeldSession>
        columns={heldColumns(
          (row) => setPending({ row, choice: availableChoices(row)[0]?.value ?? 'normal' }),
          report.can_override,
        )}
        rows={report.held}
        rowKey={(row) => `${row.source}/${row.thread_id}`}
        state={report.held.length === 0 ? 'empty' : 'ready'}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading held sessions…',
          empty: 'No session is restricted or marked not saved in this window.',
          failed: 'Failed to load held sessions.',
        }}
      />
      <ConfirmAction
        open={pending !== null}
        title="Change the decision"
        body={pending ? `Session ${pending.row.thread_id}` : undefined}
        confirmLabel="Save decision"
        busyLabel="Saving…"
        busy={override.isPending}
        tone={pending?.choice === 'erase' ? 'danger' : 'primary'}
        onCancel={() => setPending(null)}
        onConfirm={() => pending && override.mutate(pending)}
      >
        {pending && (
          <ChoiceList<ChoiceValue>
            label="New decision"
            items={availableChoices(pending.row)}
            value={pending.choice}
            onChange={(choice) => setPending({ row: pending.row, choice })}
            describe="always"
          />
        )}
      </ConfirmAction>
    </>
  )
}

const RATINGS_PAGE = 50
const MAX_BACKFILL_MS = 366 * 24 * 60 * 60 * 1000
const BACKFILL_PRESETS = [
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 30 days', days: 30 },
  { label: 'Last 90 days', days: 90 },
  { label: 'Last 180 days', days: 180 },
]

export function backfillWindow(range: DateRangeValue): BackfillWindow | null {
  const start = parseDay(range.since)
  const end = range.until ? parseDay(dayAfter(range.until)) : undefined
  if (!start || !end || end <= start) return null
  return { from: start.toISOString(), to: end.toISOString() }
}

function windowTooLong(span: BackfillWindow): boolean {
  return Date.parse(span.to) - Date.parse(span.from) > MAX_BACKFILL_MS
}

function estimateText(estimate: BackfillEstimate): string {
  const scope = `${pluralize(estimate.sessions, 'session', 'sessions')} ended in this range and need a rating, about ${pluralize(estimate.chunks_estimate, 'chunk', 'chunks')}.`
  if (estimate.estimated_usd == null)
    return `${scope} The cost of the ${estimate.provider} provider is not estimated here.`
  const cost = estimate.estimated_usd
  return `${scope} Rating them costs about ${formatUsd(cost, cost < 0.01 ? 4 : 2)}.`
}

function BackfillCost({
  client,
  span,
}: {
  client: SessionAnalysisApi
  span: BackfillWindow | null
}) {
  const tooLong = span !== null && windowTooLong(span)
  const estimate = useQuery({
    queryKey: ['admin-session-analysis', 'sensitivity-backfill-estimate', span],
    queryFn: () => client.sensitivityBackfillEstimate(span as BackfillWindow),
    enabled: span !== null && !tooLong,
  })
  if (span === null) return <Note tone="neutral">Pick the days to rate.</Note>
  if (tooLong) return <Note tone="neutral">A backfill covers at most 366 days.</Note>
  if (estimate.isPending) return <StateView state="loading" message="Estimating the cost…" />
  if (estimate.isError)
    return (
      <Note tone="neutral">{`The cost could not be estimated: ${errorDetail(estimate.error)}`}</Note>
    )
  return <Note tone="neutral">{estimateText(estimate.data)}</Note>
}

function BackfillAction({ client }: { client: SessionAnalysisApi }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [range, setRange] = useState<DateRangeValue>(() => lastDays(30))
  const span = backfillWindow(range)
  const run = useMutation({
    mutationFn: (body: BackfillWindow) => client.sensitivityBackfill(body),
    onSuccess: (result) => {
      setOpen(false)
      toast.success(
        result.status === 'already_queued'
          ? 'A backfill for these days is already queued.'
          : 'Backfill queued. Ratings appear as the run goes.',
      )
      void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
    },
  })
  return (
    <>
      <Button type="button" variant="secondary" size="small" onClick={() => setOpen(true)}>
        Backfill
      </Button>
      <ConfirmAction
        open={open}
        title="Rate earlier sessions?"
        body="Sessions that ended in these days and have no current rating are rated by the configured provider."
        confirmLabel="Start the backfill"
        busyLabel="Queuing…"
        busy={run.isPending}
        confirmDisabled={span === null || windowTooLong(span)}
        tone="primary"
        error={run.isError ? `Could not queue the backfill: ${errorDetail(run.error)}` : undefined}
        onCancel={() => setOpen(false)}
        onConfirm={() => span && run.mutate(span)}
      >
        {open && (
          <>
            <DateRangeFilter value={range} onChange={setRange} presets={BACKFILL_PRESETS} />
            <BackfillCost client={client} span={span} />
          </>
        )}
      </ConfirmAction>
    </>
  )
}

const RATING_COLUMNS: Column<Rating>[] = [
  {
    id: 'session',
    header: 'Session',
    cell: (row) => (
      <span className="tw:flex tw:flex-col">
        <span>{row.thread_id}</span>
        <small className="tw:text-muted-foreground">{row.user_id ?? 'no owner'}</small>
      </span>
    ),
  },
  {
    id: 'decision',
    header: 'Decision',
    cell: (row) => DECISION_LABELS[row.decision] ?? row.decision,
  },
  { id: 'scores', header: 'Scores', cell: (row) => scoreText(row.categories) },
  { id: 'provider', header: 'Provider', cell: (row) => row.provider ?? '—' },
  {
    id: 'rated',
    header: 'Rated',
    cell: (row) => (row.rated_at ? <Timestamp value={row.rated_at} /> : '—'),
  },
]

function RatingsTable({ client }: { client: SessionAnalysisApi }) {
  const ratings = useInfiniteQuery({
    queryKey: ['admin-session-analysis', 'sensitivity-ratings'],
    queryFn: ({ pageParam }) => client.sensitivityRatings(pageParam, RATINGS_PAGE),
    initialPageParam: 0,
    getNextPageParam: (last) => {
      const next = last.offset + last.rows.length
      return next < last.total ? next : undefined
    },
  })
  const rows = ratings.data?.pages.flatMap((page) => page.rows) ?? []
  const total = ratings.data?.pages[0]?.total ?? 0
  return (
    <IndexBody<Rating>
      columns={RATING_COLUMNS}
      rows={rows}
      rowKey={(row) => `${row.source}/${row.thread_id}`}
      state={
        ratings.isPending
          ? 'loading'
          : ratings.isError
            ? 'failed'
            : rows.length === 0
              ? 'empty'
              : 'ready'
      }
      onRetry={() => void ratings.refetch()}
      tableClassName="ds-table"
      messages={{
        loading: 'Loading ratings…',
        empty: 'No session has been rated yet.',
        failed: 'Failed to load ratings.',
      }}
      footer={
        rows.length > 0 ? (
          <LoadMore
            hasMore={ratings.hasNextPage}
            busy={ratings.isFetchingNextPage}
            onLoad={() => void ratings.fetchNextPage()}
            shown={{ count: rows.length, noun: `of ${formatNumber(total)} ratings` }}
          />
        ) : undefined
      }
    />
  )
}

export function useSensitivity(client: SessionAnalysisApi, days: number, enabled: boolean) {
  return useQuery({
    queryKey: ['admin-session-analysis', 'sensitivity', days],
    queryFn: () => client.sensitivity(days),
    enabled,
    placeholderData: keepPreviousData,
  })
}

export function sensitivitySections(ctx: PageContext): DetailSection[] {
  const { sensitivity, client } = ctx
  const report = sensitivity.data
  return [
    {
      id: 'sensitivity',
      title: 'Session sensitivity',
      frame: false,
      actions:
        report?.enabled && report.can_override ? <BackfillAction client={client} /> : undefined,
      meta: report
        ? `Last ${report.days} days — analyst sessions restricted or marked not saved.`
        : undefined,
      body: sensitivity.isPending ? (
        <StateView state="loading" message="Loading session sensitivity…" />
      ) : sensitivity.isError ? (
        <StateView
          state="failed"
          message="Failed to load session sensitivity."
          action={<Button onClick={() => void sensitivity.refetch()}>Try again</Button>}
        />
      ) : !report?.enabled ? (
        <Note tone="neutral">
          Sensitive sessions are not being checked. Turn on the Session sensitivity switch in
          Instance settings to score each analysed session and restrict confidential or personal
          ones.
        </Note>
      ) : (
        <KpiTiles label="Session sensitivity" tiles={sensitivityTiles(report)} columns={4} />
      ),
    },
    ...(report?.enabled
      ? [
          {
            id: 'held',
            title: 'Restricted and not saved sessions',
            meta: report?.can_override
              ? 'Release, restrict or erase a session on a super admin’s say-so.'
              : 'Only a super admin can change a decision.',
            body: report ? <HeldTable client={client} report={report} /> : null,
          },
        ]
      : []),
    ...(report?.enabled && report.can_override
      ? [
          {
            id: 'ratings',
            title: 'Ratings',
            meta: 'Every rated session with its scores, newest first. Only super admins see scores.',
            body: <RatingsTable client={client} />,
          },
        ]
      : []),
  ]
}
