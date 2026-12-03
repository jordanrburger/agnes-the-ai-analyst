import { Button, ButtonInline } from '@keboola/design'
import { Sparkles } from '@keboola/design/icons'
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import { apiErrorCode } from '../../api/errorMessages'
import { DialogShell, ListRow, LoadFailed, StateView, matchesAllTerms } from '../../patterns'
import { MetricTile, type MetricTileState } from '../../patterns/MetricTile'
import { DebouncedSearchInput } from '../../patterns/DebouncedSearchInput'
import { toast } from '../../patterns/toast'
import {
  CANDIDATES_KEY,
  PINS_KEY,
  type AppCandidate,
  type MetricCandidate,
  type TileCandidate,
  type TileData,
  type UsageCandidate,
  type homeDashboardApi,
} from './api'
import { MONITORING_KEY, useMonitoringHome } from './MonitoringHome'
import { UsageCard } from './UsageCard'
import { MetricCard } from './MetricCard'
import { UnpinnableMetrics } from './UnpinnableMetrics'
import { AppCard } from './AppCard'
import { APPS_GROUP, appSearchText } from './appTiles'
import { useSeen } from './useSeen'
import { METRICS_GROUP, metricSearchText, unpinnableReason } from './metricTiles'
import { USAGE_GROUP } from './usageTiles'
import { useCandidateFix, type CandidateFailure } from './candidateFix'
import { AskToTrack } from './AskToTrack'
import { NEEDS_CHAT, NoNumbersYet } from './NoNumbersYet'
import { candidateKey, candidateTileQuery, metricTileKey } from './livePins'
import { failureFix, tileBlocked, tileLabel, tileView, waitsForApproval } from './tileView'
import { FAILED_TITLE, shortTitle, tileFailure, valueFailure } from './tileFailure'

const UNPINNABLE_TITLE = 'Can’t pin this number yet'

type Client = ReturnType<typeof homeDashboardApi>

function candidateState(
  data: UseQueryResult<TileData>,
  dataMode: TileCandidate['data_mode'],
): {
  state: MetricTileState
  broken: boolean
  settled: boolean
  failure?: CandidateFailure
} {
  const value = data.data
  if (!value && !data.isError) return { state: { kind: 'loading' }, broken: false, settled: false }
  if (!value) {
    const code = apiErrorCode(data.error)
    const blocked = tileBlocked(code)
    const known = blocked.title !== tileBlocked(undefined).title
    const reason = tileFailure(data.error, dataMode)
    const status = data.error instanceof ApiError ? data.error.status : undefined
    return {
      state: {
        kind: 'unavailable',
        title: known ? blocked.title : FAILED_TITLE,
        message: known ? blocked.message : reason.message,
      },
      broken: !waitsForApproval(code),
      settled: true,
      failure: {
        fix: failureFix({ code, status, text: reason.detail, dataMode }),
        detail: reason.detail,
      },
    }
  }
  const view = tileView(value, dataMode)
  if (view.state.kind !== 'unavailable') return { state: view.state, broken: false, settled: true }
  return {
    state: { ...view.state, title: shortTitle(view.state.title) },
    broken: true,
    settled: true,
    failure: valueFailure(value, view.state.detail, dataMode),
  }
}

function CandidateCard({
  client,
  candidate,
  pressed,
  busy,
  disabled,
  brand,
  onToggle,
  onFix,
}: {
  client: Client
  candidate: TileCandidate
  pressed: boolean
  busy: boolean
  disabled: boolean
  brand: string
  onToggle: () => void
  onFix?: (prompt: string) => void
}) {
  const { ref, seen } = useSeen<HTMLDivElement>()
  const data = useQuery(candidateTileQuery(client, candidate, seen))
  const label = tileLabel(candidate.query_name, candidate.description)
  const source = candidate.artifact_title ?? 'Artifact'
  const value = data.data
  const { state, broken, settled, failure: why } = candidateState(data, candidate.data_mode)
  const unpinnable = broken && !pressed && state.kind === 'unavailable'
  const fix = useCandidateFix({
    client,
    candidate,
    failure: unpinnable ? why : undefined,
    brand,
    retrying: data.isFetching,
    onRetry: () => void data.refetch(),
    onFix,
  })
  const shown = unpinnable ? { ...state, title: UNPINNABLE_TITLE, ...fix } : state
  const select = { pressed, onToggle, busy, disabled: (disabled || broken || !settled) && !pressed }
  return (
    <div ref={ref} className="metric-gallery__cell">
      <MetricTile
        label={label}
        state={shown}
        source={source}
        updated={value?.refreshed_at}
        stale={value ? tileView(value).stale : undefined}
        select={select}
      />
    </div>
  )
}

export interface CandidateGroup {
  id: string
  title: string
  items: TileCandidate[]
}

function groupCandidates(rows: TileCandidate[], rank: Map<string, number>): CandidateGroup[] {
  const groups = new Map<string, CandidateGroup>()
  const ordered = [...rows].sort(
    (a, b) => (rank.get(candidateKey(a)) ?? rank.size) - (rank.get(candidateKey(b)) ?? rank.size),
  )
  for (const row of ordered) {
    const group = groups.get(row.artifact_id) ?? {
      id: row.artifact_id,
      title: row.artifact_title ?? 'Artifact',
      items: [],
    }
    group.items.push(row)
    groups.set(row.artifact_id, group)
  }
  return [...groups.values()]
}

const GALLERY_COLUMNS = 3

interface Placed {
  group: CandidateGroup
  span: number
}

export function packed(groups: CandidateGroup[]): Placed[] {
  const rest = [...groups]
  const out: Placed[] = []
  while (rest.length > 0) {
    let room = GALLERY_COLUMNS
    for (let i = 0; i < rest.length && room > 0;) {
      const span = Math.min(rest[i]!.items.length, GALLERY_COLUMNS)
      if (span <= room) {
        out.push({ group: rest.splice(i, 1)[0]!, span })
        room -= span
      } else i += 1
    }
  }
  return out
}

function openingRank(rows: TileCandidate[]): Map<string, number> {
  const byArtifact = new Map<string, TileCandidate[]>()
  for (const row of rows)
    byArtifact.set(row.artifact_id, [...(byArtifact.get(row.artifact_id) ?? []), row])
  const artifacts = [...byArtifact.values()].sort(
    (a, b) => Number(b.some((c) => c.pinned)) - Number(a.some((c) => c.pinned)),
  )
  const order = artifacts.flatMap((items) =>
    [...items].sort((a, b) => Number(b.pinned) - Number(a.pinned)),
  )
  return new Map(order.map((c, index) => [candidateKey(c), index]))
}

export default function AddTileGallery({
  open,
  client,
  full,
  onClose,
  restoreFocus,
  brand,
  onTrack,
}: {
  open: boolean
  client: Client
  full: boolean
  onClose: () => void
  restoreFocus: () => void
  brand: string
  onTrack?: (text: string) => void
}) {
  const queryClient = useQueryClient()
  const monitoring = useMonitoringHome()
  const [asking, setAsking] = useState(false)
  useEffect(() => {
    if (!open) setAsking(false)
  }, [open])
  const [term, setTerm] = useState('')
  const [handing, setHanding] = useState<string | null>(null)
  const [rank, setRank] = useState<Map<string, number> | null>(null)
  const catalog = useQuery({
    queryKey: CANDIDATES_KEY,
    queryFn: client.candidates,
    enabled: open,
  })
  const candidates = { ...catalog, data: catalog.data?.candidates }
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins, enabled: open })
  useEffect(() => {
    if (!open) setRank(null)
    else if (!rank && candidates.data) setRank(openingRank(candidates.data))
  }, [open, rank, candidates.data])
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: PINS_KEY })
    void queryClient.invalidateQueries({ queryKey: CANDIDATES_KEY })
    void queryClient.invalidateQueries({ queryKey: MONITORING_KEY })
  }
  const pin = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (c: TileCandidate) => client.pin(c.artifact_id, c.query_name),
    onSuccess: refresh,
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const unpin = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (c: TileCandidate) => {
      const id = pins.data?.pins.find(
        (p) => p.artifact_id === c.artifact_id && p.query_name === c.query_name,
      )?.id
      return id ? client.unpin(id) : Promise.reject(new Error('not pinned'))
    },
    onSuccess: refresh,
    onError: () => toast.error('Could not remove this number. Try again.'),
  })
  const usagePinId = (key: string) =>
    pins.data?.pins.find((p) => p.kind === 'usage' && p.query_name === key)?.id
  const pinUsage = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (u: UsageCandidate) => client.pinUsage(u.key),
    onSuccess: refresh,
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const unpinUsage = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (u: UsageCandidate) => {
      const id = usagePinId(u.key)
      return id ? client.unpin(id) : Promise.reject(new Error('not pinned'))
    },
    onSuccess: refresh,
    onError: () => toast.error('Could not remove this number. Try again.'),
  })
  const usageBusy = (u: UsageCandidate) =>
    (pinUsage.isPending && pinUsage.variables?.key === u.key) ||
    (unpinUsage.isPending && unpinUsage.variables?.key === u.key)
  const usagePressed = (u: UsageCandidate) => {
    if (pinUsage.isPending && pinUsage.variables?.key === u.key) return true
    if (unpinUsage.isPending && unpinUsage.variables?.key === u.key) return false
    return u.pinned
  }
  const metricPinId = (metricId: string) =>
    pins.data?.pins.find((p) => p.kind === 'metric' && p.query_name === metricId)?.id
  const pinMetric = useMutation({
    mutationFn: (m: MetricCandidate) => client.pinMetric(m.metric_id),
    meta: { success: { inPlace: true } },
    onSuccess: refresh,
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const unpinMetric = useMutation({
    mutationFn: (m: MetricCandidate) => {
      const id = metricPinId(m.metric_id)
      return id ? client.unpin(id) : Promise.reject(new Error('not pinned'))
    },
    meta: { success: { inPlace: true } },
    onSuccess: refresh,
    onError: () => toast.error('Could not remove this number. Try again.'),
  })
  const metricBusy = (m: MetricCandidate) =>
    (pinMetric.isPending && pinMetric.variables?.metric_id === m.metric_id) ||
    (unpinMetric.isPending && unpinMetric.variables?.metric_id === m.metric_id)
  const metricPressed = (m: MetricCandidate) => {
    if (pinMetric.isPending && pinMetric.variables?.metric_id === m.metric_id) return true
    if (unpinMetric.isPending && unpinMetric.variables?.metric_id === m.metric_id) return false
    return m.pinned
  }
  const appPinId = (a: AppCandidate) =>
    pins.data?.pins.find(
      (p) => p.kind === 'app' && p.artifact_id === a.app && p.query_name === a.metric,
    )?.id
  const sameApp = (x: AppCandidate, y: AppCandidate) => x.app === y.app && x.metric === y.metric
  const pinApp = useMutation({
    mutationFn: (a: AppCandidate) => client.pinApp(a.app, a.metric),
    meta: { success: { inPlace: true } },
    onSuccess: refresh,
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const unpinApp = useMutation({
    mutationFn: (a: AppCandidate) => {
      const id = appPinId(a)
      return id ? client.unpin(id) : Promise.reject(new Error('not pinned'))
    },
    meta: { success: { inPlace: true } },
    onSuccess: refresh,
    onError: () => toast.error('Could not remove this number. Try again.'),
  })
  const appBusy = (a: AppCandidate) =>
    (pinApp.isPending && !!pinApp.variables && sameApp(pinApp.variables, a)) ||
    (unpinApp.isPending && !!unpinApp.variables && sameApp(unpinApp.variables, a))
  const appPressed = (a: AppCandidate) => {
    if (pinApp.isPending && pinApp.variables && sameApp(pinApp.variables, a)) return true
    if (unpinApp.isPending && unpinApp.variables && sameApp(unpinApp.variables, a)) return false
    return a.pinned
  }
  const pending = (c: TileCandidate) =>
    (pin.isPending && pin.variables && candidateKey(pin.variables) === candidateKey(c)) ||
    (unpin.isPending && unpin.variables && candidateKey(unpin.variables) === candidateKey(c))
  const pressedOf = (c: TileCandidate) => {
    if (pin.isPending && pin.variables && candidateKey(pin.variables) === candidateKey(c))
      return true
    if (unpin.isPending && unpin.variables && candidateKey(unpin.variables) === candidateKey(c))
      return false
    return c.pinned
  }
  const pinnedCount = pins.data?.pins.length
  const limit = pins.data?.limit ?? 8
  const atLimit = pinnedCount === undefined ? full : pinnedCount >= limit
  const toggle = (c: TileCandidate) => {
    if (pending(c)) return
    if (pressedOf(c)) unpin.mutate(c)
    else if (!atLimit) pin.mutate(c)
  }
  const toggleUsage = (u: UsageCandidate) => {
    if (usageBusy(u)) return
    if (usagePressed(u)) unpinUsage.mutate(u)
    else if (!atLimit) pinUsage.mutate(u)
  }
  const toggleMetric = (m: MetricCandidate) => {
    if (metricBusy(m)) return
    if (metricPressed(m)) unpinMetric.mutate(m)
    else if (!atLimit) pinMetric.mutate(m)
  }
  const toggleApp = (a: AppCandidate) => {
    if (appBusy(a)) return
    if (appPressed(a)) unpinApp.mutate(a)
    else if (!atLimit) pinApp.mutate(a)
  }
  const apps = (catalog.data?.apps ?? []).filter((a) => matchesAllTerms(appSearchText(a), term))
  const metrics = (catalog.data?.metrics ?? []).filter((m) =>
    matchesAllTerms(metricSearchText(m), term),
  )
  const metricValues = useQueries({
    queries: metrics.map((m) => ({
      queryKey: metricTileKey(m.metric_id),
      queryFn: () => client.metricData(m.metric_id),
      enabled: open && queryClient.getQueryData(metricTileKey(m.metric_id)) !== undefined,
      staleTime: 60_000,
      retry: false,
    })),
  })
  const reasons = metrics.map((m, index) =>
    metricPressed(m) ? null : unpinnableReason(metricValues[index]?.data),
  )
  const pinnable = metrics.filter((_, index) => reasons[index] === null)
  const unpinnable = metrics.flatMap((metric, index) => {
    const reason = reasons[index]
    return reason === null || reason === undefined ? [] : [{ metric, reason }]
  })
  const usage = (catalog.data?.usage ?? []).filter((u) =>
    matchesAllTerms([USAGE_GROUP, u.label, u.description], term),
  )
  const groups = useMemo(() => {
    const rows = (candidates.data ?? []).filter((c) =>
      matchesAllTerms([c.artifact_title ?? '', c.query_name, c.description ?? ''], term),
    )
    return groupCandidates(rows, rank ?? openingRank(candidates.data ?? []))
  }, [candidates.data, term, rank])
  const subject = term.trim()
  const track =
    onTrack && !atLimit ? (
      asking ? (
        <AskToTrack brand={brand} initial={subject} onCancel={() => setAsking(false)} />
      ) : (
        <ListRow
          mark={
            <span className="metric-gallery__ask" aria-hidden="true">
              <Sparkles size={16} />
            </span>
          }
          title={
            subject ? `Ask ${brand} to track “${subject}”…` : `Ask ${brand} to track a number…`
          }
          sub={`Say what you want to follow and ${brand} sets it up for you`}
          onClick={() => setAsking(true)}
        />
      )
    ) : !atLimit ? (
      <ListRow
        interactive={false}
        muted
        mark={
          <span className="metric-gallery__ask" aria-hidden="true">
            <Sparkles size={16} />
          </span>
        }
        title={`Ask ${brand} to track a number…`}
        sub={NEEDS_CHAT}
      />
    ) : null
  const fix = onTrack
    ? (prompt: string) => {
        setHanding(prompt)
        onClose()
      }
    : undefined
  const count = pinnedCount ?? 0
  const none =
    catalog.isSuccess &&
    catalog.data.candidates.length === 0 &&
    (catalog.data.usage ?? []).length === 0 &&
    (catalog.data.metrics ?? []).length === 0 &&
    (catalog.data.apps ?? []).length === 0
  const appsGroup =
    apps.length > 0 ? (
      <section
        className="metric-gallery__group"
        aria-label={APPS_GROUP}
        data-span={Math.min(apps.length, GALLERY_COLUMNS)}
      >
        <h3 className="metric-gallery__heading">{APPS_GROUP}</h3>
        <div
          className="metric-gallery__cards"
          role="group"
          aria-label={APPS_GROUP}
          data-count={Math.min(apps.length, GALLERY_COLUMNS)}
        >
          {apps.map((a) => (
            <AppCard
              key={`${a.app}:${a.metric}`}
              candidate={a}
              pressed={appPressed(a)}
              busy={appBusy(a)}
              disabled={atLimit}
              onToggle={() => toggleApp(a)}
            />
          ))}
        </div>
      </section>
    ) : null
  const usageGroup =
    usage.length > 0 ? (
      <section
        className="metric-gallery__group"
        aria-label={USAGE_GROUP}
        data-span={Math.min(usage.length, GALLERY_COLUMNS)}
      >
        <h3 className="metric-gallery__heading">{USAGE_GROUP}</h3>
        <div
          className="metric-gallery__cards"
          role="group"
          aria-label={USAGE_GROUP}
          data-count={Math.min(usage.length, GALLERY_COLUMNS)}
        >
          {usage.map((u) => (
            <UsageCard
              key={u.key}
              client={client}
              candidate={u}
              pressed={usagePressed(u)}
              busy={usageBusy(u)}
              disabled={atLimit}
              onToggle={() => toggleUsage(u)}
            />
          ))}
        </div>
      </section>
    ) : null
  const metricsSpan =
    unpinnable.length > 0
      ? GALLERY_COLUMNS
      : Math.max(Math.min(pinnable.length, GALLERY_COLUMNS), 1)
  const metricsGroup =
    metrics.length > 0 ? (
      <section className="metric-gallery__group" aria-label={METRICS_GROUP} data-span={metricsSpan}>
        <h3 className="metric-gallery__heading">{METRICS_GROUP}</h3>
        {pinnable.length > 0 && (
          <div
            className="metric-gallery__cards"
            role="group"
            aria-label={METRICS_GROUP}
            data-count={unpinnable.length > 0 ? GALLERY_COLUMNS : metricsSpan}
          >
            {pinnable.map((m) => (
              <MetricCard
                key={m.metric_id}
                client={client}
                candidate={m}
                pressed={metricPressed(m)}
                busy={metricBusy(m)}
                disabled={atLimit}
                onToggle={() => toggleMetric(m)}
              />
            ))}
          </div>
        )}
        {unpinnable.length > 0 && <UnpinnableMetrics items={unpinnable} />}
      </section>
    ) : null
  const searchLabel =
    (catalog.data?.candidates ?? []).length > 0 ? 'Search numbers and artifacts' : 'Search numbers'
  return (
    <DialogShell
      open={open}
      title="Add numbers to Home"
      size="wide"
      onDismiss={onClose}
      handOff={
        handing !== null && onTrack
          ? () => {
              onTrack(handing)
              setHanding(null)
            }
          : restoreFocus
      }
      body={
        atLimit
          ? `Home holds ${limit} numbers. Unpin one to add another.`
          : none
            ? 'Keep the numbers you check every day on Home. Each person sees them with their own access.'
            : 'Pick the numbers you want to see every day. Each person sees them with their own access.'
      }
      actions={
        <>
          {monitoring && (
            <ButtonInline
              color="link"
              onClick={() => {
                onClose()
                monitoring.followSets()
              }}
            >
              Follow number sets
            </ButtonInline>
          )}
          <span className="metric-gallery__count" aria-live="polite">
            {count} of {limit} on Home
          </span>
          <Button variant={asking ? 'secondary' : 'primary'} onClick={onClose}>
            Done
          </Button>
        </>
      }
    >
      <div className="metric-gallery">
        {track}
        {!none && (
          <DebouncedSearchInput
            q={term}
            label={searchLabel}
            placeholder={searchLabel}
            onCommit={setTerm}
          />
        )}
        {candidates.isPending ? (
          <StateView state="loading" message="Finding numbers you can pin…" />
        ) : candidates.isError ? (
          <LoadFailed what="the numbers you can pin" query={candidates} />
        ) : none ? (
          <NoNumbersYet brand={brand} canAsk={Boolean(onTrack) && !atLimit} />
        ) : groups.length === 0 && !usageGroup && !metricsGroup && !appsGroup ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <div className="metric-gallery__groups">
            {metricsGroup}
            {appsGroup}
            {usageGroup}
            {packed(groups).map(({ group, span }) => (
              <section
                key={group.id}
                className="metric-gallery__group"
                aria-label={group.title}
                data-span={span}
              >
                <h3 className="metric-gallery__heading" title={group.title}>
                  {group.title}
                </h3>
                <div
                  className="metric-gallery__cards"
                  role="group"
                  aria-label={group.title}
                  data-count={span}
                >
                  {group.items.map((c) => (
                    <CandidateCard
                      key={candidateKey(c)}
                      client={client}
                      candidate={c}
                      pressed={pressedOf(c)}
                      busy={Boolean(pending(c))}
                      disabled={atLimit}
                      brand={brand}
                      onToggle={() => toggle(c)}
                      onFix={fix}
                    />
                  ))}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>
    </DialogShell>
  )
}
