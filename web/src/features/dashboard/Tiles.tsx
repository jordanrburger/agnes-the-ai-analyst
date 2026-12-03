import { Button, ButtonInline } from '@keboola/design'
import { ChartLine, Pencil, Plus, RotateCw, SearchIcon, Sparkles } from '@keboola/design/icons'
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { ApiError } from '../../api/errors'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import {
  AppLink,
  DialogShell,
  ListRow,
  LoadFailed,
  StateView,
  matchesAllTerms,
} from '../../patterns'
import { LandingArrange } from '../../patterns/LandingArrange'
import { LandingSection } from '../../patterns/LandingPage'
import {
  MetricTile,
  MetricTileAdd,
  MetricTileGrid,
  MetricTileNotice,
  MetricTileSuggested,
  type MetricTileState,
} from '../../patterns/MetricTile'
import { SectionEmpty, SectionFailed } from '../../patterns/SectionEmpty'
import { DebouncedSearchInput } from '../../patterns/DebouncedSearchInput'
import { IconButton } from '../../patterns/IconButton'
import { toast } from '../../patterns/toast'
import {
  PINS_KEY,
  type AgentResult,
  type HomePin,
  type HomePinList,
  type AppCandidate,
  type MetricCandidate,
  type TileCandidate,
  type TileCandidateList,
  type TileData,
  type UsageCandidate,
  type homeDashboardApi,
} from './api'
import { MONITORING_KEY, useMonitoringHome } from './MonitoringHome'
import { UsageCard } from './UsageCard'
import { ReportNumberPanel } from './ReportNumberPanel'
import { MetricCard } from './MetricCard'
import { UnpinnableMetrics } from './UnpinnableMetrics'
import { AppCard } from './AppCard'
import {
  APPS_GROUP,
  APP_UNAVAILABLE,
  appHref,
  appTileKey,
  appSearchText,
  appWhyQuestion,
  staleLabel,
} from './appTiles'
import { useSeen } from './useSeen'
import {
  METRICS_GROUP,
  METRIC_UNAVAILABLE,
  metricHref,
  metricSearchText,
  metricWhyQuestion,
  unpinnableReason,
} from './metricTiles'
import { USAGE_GROUP, USAGE_UNAVAILABLE, pinSource } from './usageTiles'
import { credentialFailure, useCandidateFix, type CandidateFailure } from './candidateFix'
import { AskToTrack, trackPrompt } from './AskToTrack'
import { askInChat } from './HomeAsk'
import { NEEDS_CHAT, NoNumbersYet } from './NoNumbersYet'
import { SuggestedNumbers } from './SuggestedNumbers'
import { candidateKey, candidateTileQuery, metricTileKey, tileQuery } from './livePins'
import { NUMBERS_ID, suggestedNumbers } from './model'
import { lastShape, rememberShape, useSettledHeight } from './lastShape'
import { keepAcronyms } from '../../patterns/titleText'
import {
  calm,
  failureFix,
  reviewHref,
  tileBlocked,
  humanFailure,
  nameKey,
  repeatedNames,
  tileLabel,
  tileStatus,
  tileView,
  waitingTitle,
  waitsForApproval,
} from './tileView'
import { HOME_ITEM_NUMBER } from './homeEvents'
import { currentBrand } from '../../brand'

const REPORT_TRACK = { item: HOME_ITEM_NUMBER, kind: 'agent' }

type Client = ReturnType<typeof homeDashboardApi>

const reportTag = (agent?: string) => (agent ? `From ${keepAcronyms(agent)}` : 'From a report')

const CANDIDATES_KEY = ['home-dashboard', 'tile-candidates'] as const

const UNAVAILABLE: Record<string, { title: string; message: string }> = {
  removed: {
    title: 'This number was removed',
    message: 'The artifact it came from is in the trash or was deleted.',
  },
  no_access: {
    title: 'You can’t see this number anymore',
    message: 'Your access to the artifact it comes from ended.',
  },
  query_gone: {
    title: 'This number was removed',
    message: 'The artifact no longer has this query.',
  },
  no_live_data: {
    title: 'Live data is off',
    message: 'The artifact’s owner turned its live data off.',
  },
  held: {
    title: 'Waiting for an admin to approve this number',
    message: 'It will show here once the check on its artifact is done.',
  },
}

type TileQuery = UseQueryResult<TileData>

function failure(
  error: unknown,
  dataMode?: TileCandidate['data_mode'],
): { message: string; detail?: string } {
  const detail = error instanceof ApiError ? error.detail : undefined
  const raw =
    detail && typeof detail === 'object' && 'message' in detail
      ? (detail as { message?: unknown }).message
      : undefined
  const text = typeof raw === 'string' && raw ? raw : humanError(error)
  return {
    message: humanFailure({
      code: apiErrorCode(error),
      status: error instanceof ApiError ? error.status : undefined,
      text,
      dataMode,
    }),
    detail: text || undefined,
  }
}

function whyQuestion(label: string, pin: HomePin): string {
  if (pin.kind === 'usage') return `Why did “${label}” change against the previous 30 days?`
  if (pin.kind === 'metric') return metricWhyQuestion(label)
  if (pin.kind === 'app') return appWhyQuestion(label, pin.artifact_title ?? pin.artifact_id)
  return `Why is “${label}” at its current value? It comes from the “${pin.artifact_title ?? 'pinned'}” artifact (query ${pin.query_name}).`
}

const UNAVAILABLE_BY_KIND: Record<
  HomePin['kind'],
  Record<string, { title: string; message: string }>
> = {
  artifact: UNAVAILABLE,
  usage: USAGE_UNAVAILABLE,
  metric: METRIC_UNAVAILABLE,
  app: APP_UNAVAILABLE,
}

const unavailableOf = (pin: HomePin) => {
  const reasons = UNAVAILABLE_BY_KIND[pin.kind ?? 'artifact']
  return reasons[pin.unavailable_reason ?? ''] ?? Object.values(reasons)[0]!
}

function pinHref(pin: HomePin): string | undefined {
  if (pin.kind === 'usage') return undefined
  if (pin.kind === 'metric') return metricHref(pin.query_name)
  if (pin.kind === 'app') return appHref(pin.artifact_id)
  return `/artifacts/${encodeURIComponent(pin.artifact_id)}`
}

function ReviewButton({ href }: { href: string }) {
  return (
    <Button variant="secondary" size="small" asChild>
      <AppLink href={href}>Review and approve</AppLink>
    </Button>
  )
}

function ReviewLink({ href, isAdmin }: { href: string; isAdmin: boolean }) {
  if (!isAdmin) return null
  return <ReviewButton href={href} />
}

function RetryButton({ onRetry }: { onRetry: () => void }) {
  return (
    <Button variant="secondary" size="small" onClick={onRetry}>
      <RotateCw size={14} aria-hidden />
      Retry
    </Button>
  )
}

const FAILED_TITLE = 'Couldn’t load'

const UNPINNABLE_TITLE = 'Can’t pin this number yet'

const shortTitle = (title: string) =>
  title === tileBlocked(undefined).title ? FAILED_TITLE : title

const dataModeOf = (value: TileData): TileCandidate['data_mode'] | undefined =>
  value.mode === 'shared' || value.mode === 'viewer' ? value.mode : undefined

function valueFailure(
  value: TileData,
  detail: string | undefined,
  dataMode: TileCandidate['data_mode'] | undefined,
): CandidateFailure {
  return {
    fix: failureFix({ text: detail, dataMode }),
    detail,
    connection: value.error_connection?.key,
  }
}

function PinnedTile({
  client,
  pin,
  data,
  isAdmin,
  brand,
  onRemove,
  shaped = false,
  sameName = false,
}: {
  client: Client
  pin: HomePin
  data: TileQuery
  isAdmin: boolean
  brand: string
  onRemove: (pin: HomePin) => void
  shaped?: boolean
  sameName?: boolean
}) {
  const monitoring = useMonitoringHome()
  const flagged = tileStatus({ kind: 'loading' }, !!monitoring?.attention(pin))
  const after = monitoring?.decoration(pin)
  const label = tileLabel(pin.query_name, pin.query_description)
  const removeLabel =
    monitoring?.tracks(pin) && !monitoring.followedOnly(pin)
      ? 'Unpin and stop checking'
      : 'Unpin from Home'
  const href = pinHref(pin)
  const queryClient = useQueryClient()
  const retry = () => {
    if (pin.kind !== 'app') return void data.refetch()
    void client
      .appData(pin.artifact_id, pin.query_name, true)
      .then((fresh) => queryClient.setQueryData(appTileKey(pin.artifact_id, pin.query_name), fresh))
      .catch(() => undefined)
  }
  const broken = pin.kind === 'artifact' && data.data?.error ? data.data : undefined
  const fix = useCandidateFix({
    client,
    candidate: pin,
    failure: broken
      ? credentialFailure(valueFailure(broken, broken.error ?? undefined, dataModeOf(broken)))
      : undefined,
    brand,
    retrying: data.isFetching,
    onRetry: retry,
  })
  const remove = () => onRemove(pin)
  const track = { item: HOME_ITEM_NUMBER, kind: pin.kind }
  const openEarly = monitoring?.opener(pin, flagged)
  if (!pin.available) {
    const why = unavailableOf(pin)
    return (
      <MetricTile
        track={track}
        shaped={shaped}
        after={after}
        status={flagged}
        label={label}
        showSource={sameName}
        state={{
          kind: 'unavailable',
          title: why.title,
          message: why.message,
          action: (
            <Button variant="secondary" size="small" onClick={remove}>
              Remove
            </Button>
          ),
        }}
      />
    )
  }
  if (data.isPending)
    return (
      <MetricTile
        track={track}
        shaped={shaped}
        after={after}
        status={flagged}
        label={label}
        showSource={sameName}
        href={href}
        onRemove={remove}
        removeLabel={removeLabel}
        onOpen={openEarly}
        state={{ kind: 'loading' }}
      />
    )
  const value = data.data
  const source = pinSource(pin, value?.title ?? pin.artifact_title ?? 'Artifact')
  if (!value) {
    const code = apiErrorCode(data.error)
    const blocked = tileBlocked(code)
    const known = blocked.title !== tileBlocked(undefined).title
    if (known)
      return (
        <MetricTile
          track={track}
          shaped={shaped}
          after={after}
          status={flagged}
          label={label}
          showSource={sameName}
          href={href}
          source={source}
          onRemove={remove}
          removeLabel={removeLabel}
          onOpen={openEarly}
          state={{
            kind: 'unavailable',
            title: blocked.title,
            message: blocked.message,
            action:
              waitsForApproval(code) && href ? (
                <ReviewLink href={href} isAdmin={isAdmin} />
              ) : undefined,
          }}
        />
      )
    const reason = failure(data.error)
    return (
      <MetricTile
        track={track}
        shaped={shaped}
        after={after}
        status={flagged}
        label={label}
        showSource={sameName}
        href={href}
        source={source}
        onRemove={remove}
        removeLabel={removeLabel}
        onOpen={openEarly}
        state={{
          kind: 'unavailable',
          title: FAILED_TITLE,
          message: reason.message,
          detail: reason.detail,
          action: <RetryButton onRetry={retry} />,
        }}
      />
    )
  }
  const view = tileView(value, dataModeOf(value))
  if (view.state.kind === 'unavailable')
    return (
      <MetricTile
        track={track}
        shaped={shaped}
        after={after}
        status={flagged}
        label={label}
        showSource={sameName}
        href={href}
        source={source}
        onRemove={remove}
        removeLabel={removeLabel}
        onOpen={openEarly}
        updated={value.refreshed_at}
        state={{
          ...view.state,
          title: shortTitle(view.state.title),
          ...((pin.kind === 'metric' || pin.kind === 'app') && value.error
            ? { message: value.error }
            : {}),
          ...(fix.action ? fix : { action: <RetryButton onRetry={retry} /> }),
        }}
      />
    )
  const status = tileStatus(view.state, !!monitoring?.attention(pin))
  const found = shaped && status?.tone === 'bad' ? monitoring?.findingFor(pin) : undefined
  const opener = monitoring?.opener(pin, status)
  const moved =
    view.state.kind === 'ready' &&
    (view.state.change?.movement === 'up' || view.state.change?.movement === 'down')
  return (
    <MetricTile
      track={track}
      after={after}
      label={label}
      showSource={sameName}
      href={href}
      source={source}
      onRemove={remove}
      removeLabel={removeLabel}
      onAsk={moved ? () => askInChat(whyQuestion(label, pin)) : undefined}
      onOpen={opener}
      status={status}
      state={calm(view.state, shaped)}
      shaped={shaped}
      wide={!!found}
      finding={
        found && {
          headline: found.headline,
        }
      }
      stale={view.stale || data.isError || !!value.stale}
      staleLabel={staleLabel(value)}
      updated={value.refreshed_at}
      problem={
        data.isError
          ? { text: 'Couldn’t refresh', action: <RetryButton onRetry={retry} /> }
          : value.stale
            ? { text: 'Showing the last value', action: <RetryButton onRetry={retry} /> }
            : undefined
      }
    />
  )
}

function candidateState(
  data: TileQuery,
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
    const reason = failure(data.error, dataMode)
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

const pickHint = (usage: boolean, metrics: boolean) => {
  if (metrics) return 'Pin one of your metrics'
  return usage
    ? 'Pin a usage number or one from an artifact'
    : 'Pin one from an artifact with live data'
}

export function addTileHint(usage: boolean, metrics = false): string {
  return pickHint(usage, metrics)
}

export function AddTileDialog({
  open,
  client,
  full,
  onClose,
  brand,
  onTrack,
}: {
  open: boolean
  client: Client
  full: boolean
  onClose: () => void
  brand: string
  onTrack?: (text: string) => void
}) {
  const queryClient = useQueryClient()
  const monitoring = useMonitoringHome()
  const guided = !!client.features.guidedAdd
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
      guided && asking ? (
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
          sub={
            guided
              ? `Say what you want to follow and ${brand} sets it up for you`
              : 'Describe it and it gets built with live data you can pin here'
          }
          onClick={() => {
            if (guided) {
              setAsking(true)
              return
            }
            setHanding(trackPrompt(subject))
            onClose()
          }}
        />
      )
    ) : guided && !atLimit ? (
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
          : null
      }
      body={
        atLimit
          ? `Home holds ${limit} numbers. Unpin one to add another.`
          : guided && none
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
          <Button variant={guided && asking ? 'secondary' : 'primary'} onClick={onClose}>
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
          <NoNumbersYet guided={guided} brand={brand} canAsk={Boolean(onTrack) && !atLimit} />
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

const ROW = 4

const STARTERS_CHECKED = 8

const readsSnapshotOnly = (c: TileCandidate) => c.data_mode === 'shared'

function keepValues(next: HomePinList, old: HomePinList | undefined): HomePinList {
  const known = new Map((old?.pins ?? []).map((pin) => [pin.id, pin.last_value]))
  return {
    ...next,
    pins: next.pins.map((pin) => ({ ...pin, last_value: pin.last_value ?? known.get(pin.id) })),
  }
}

const WAITING = 'waiting'

const PIN_ORDER_KEY = ['home-dashboard', 'pin-order'] as const

export function inOrder(list: HomePinList, ids: string[]): HomePinList {
  const rank = new Map(ids.map((id, index) => [id, index]))
  const pins = [...list.pins]
    .sort((a, b) => (rank.get(a.id) ?? ids.length) - (rank.get(b.id) ?? ids.length))
    .map((pin, position) => ({ ...pin, position }))
  return { ...list, pins }
}

export function pinOrderToRestore(saved: string[], current: string[]): string[] | null {
  const kept = saved.filter((id) => current.includes(id))
  const next = [...kept, ...current.filter((id) => !kept.includes(id))]
  return next.every((id, index) => id === current[index]) ? null : next
}

export function usePinOrderSnapshot(client: Client) {
  const queryClient = useQueryClient()
  const restore = useMutation({
    mutationKey: PIN_ORDER_KEY,
    scope: { id: 'home-pin-order' },
    meta: { success: { inPlace: true } },
    mutationFn: (ids: string[]) => client.reorder(ids),
    onMutate: async (ids) => {
      await queryClient.cancelQueries({ queryKey: PINS_KEY })
      queryClient.setQueryData<HomePinList>(PINS_KEY, (old) => (old ? inOrder(old, ids) : old))
    },
    onSuccess: (data) => {
      if (queryClient.isMutating({ mutationKey: PIN_ORDER_KEY }) > 1) return
      queryClient.setQueryData<HomePinList>(PINS_KEY, (old) => keepValues(data, old))
    },
    onError: () => {
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      toast.error('Could not put your numbers back in their order. Try again.')
    },
  })
  const take = () => queryClient.getQueryData<HomePinList>(PINS_KEY)?.pins.map((pin) => pin.id)
  const putBack = (saved: string[] | undefined) => {
    const current = take()
    const next = saved && current ? pinOrderToRestore(saved, current) : null
    if (next) restore.mutate(next)
    return next !== null
  }
  return { take, putBack }
}

export function NumberSearch({ q, onCommit }: { q: string; onCommit: (value: string) => void }) {
  const [open, setOpen] = useState(q !== '')
  const [focusTo, setFocusTo] = useState<'input' | 'toggle' | null>(null)
  const [round, setRound] = useState(0)
  const toggle = useRef<HTMLButtonElement>(null)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (q) setOpen(true)
  }, [q])
  useEffect(() => {
    if (focusTo === 'input' && open) input.current?.focus()
    if (focusTo === 'toggle' && !open) toggle.current?.focus()
    if (focusTo) setFocusTo(null)
  }, [focusTo, open])
  const empty = () => (input.current?.value ?? '').trim() === ''
  const close = (focus: boolean) => {
    setOpen(false)
    if (focus) setFocusTo('toggle')
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    if (empty()) close(true)
    else {
      onCommit('')
      setRound((n) => n + 1)
      setFocusTo('input')
    }
  }
  if (!open)
    return (
      <IconButton
        ref={toggle}
        variant="invisible"
        size="icon-sm"
        label="Find a number"
        aria-expanded={false}
        onClick={() => {
          setOpen(true)
          setFocusTo('input')
        }}
      >
        <SearchIcon aria-hidden size={16} />
      </IconButton>
    )
  return (
    <div
      className="number-search"
      onKeyDown={onKeyDown}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null) && empty())
          close(false)
      }}
    >
      <DebouncedSearchInput
        key={round}
        q={q}
        inputRef={input}
        label="Find a number"
        placeholder="Find a number"
        onCommit={onCommit}
      />
    </div>
  )
}

export function Tiles({
  client,
  isAdmin = false,
  editing = false,
  results = [],
  brand = currentBrand().full,
  onTrack,
  byAttention = false,
  agents,
}: {
  client: Client
  isAdmin?: boolean
  editing?: boolean
  results?: AgentResult[]
  brand?: string
  onTrack?: (text: string) => void
  byAttention?: boolean
  agents?: { id: string; name: string }[] | null
}) {
  const queryClient = useQueryClient()
  const monitoring = useMonitoringHome()
  const [adding, setAdding] = useState(false)
  const guided = !!client.features.guidedAdd
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const reorder = useMutation({
    meta: { success: { inPlace: true } },
    mutationKey: PIN_ORDER_KEY,
    scope: { id: 'home-pin-order' },
    mutationFn: (ids: string[]) => client.reorder(ids),
    onMutate: async (ids) => {
      await queryClient.cancelQueries({ queryKey: PINS_KEY })
      const previous = queryClient.getQueryData<HomePinList>(PINS_KEY)
      queryClient.setQueryData<HomePinList>(PINS_KEY, (old) => (old ? inOrder(old, ids) : old))
      return { previous }
    },
    onSuccess: (data) => {
      if (queryClient.isMutating({ mutationKey: PIN_ORDER_KEY }) > 1) return
      queryClient.setQueryData<HomePinList>(PINS_KEY, (old) => keepValues(data, old))
    },
    onError: (_error, _ids, context) => {
      if (context?.previous) queryClient.setQueryData(PINS_KEY, context.previous)
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      toast.error('Could not move the tile. Try again.')
    },
  })
  const unpin = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (pin: HomePin) => client.unpin(pin.id),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      void queryClient.invalidateQueries({ queryKey: MONITORING_KEY })
    },
  })
  const list = pins.data?.pins ?? []
  const limit = pins.data?.limit ?? 8
  const [report, setReport] = useState<string | null>(null)
  const suggested = suggestedNumbers(results, ROW - list.length)
  const monitoredExtras = monitoring?.extras(list, byAttention) ?? []
  const repeated = repeatedNames([
    ...list.map((pin) => tileLabel(pin.query_name, pin.query_description)),
    ...monitoredExtras.map((extra) => extra.label),
  ])
  const numberSearch = monitoring?.search ?? ''
  const filled = list.length + suggested.length + monitoredExtras.length
  const canAdd = list.length < limit
  const addTile = canAdd && list.length < ROW && filled % ROW !== 0
  const starters = useQuery({
    queryKey: CANDIDATES_KEY,
    queryFn: client.candidates,
    enabled: pins.isSuccess && filled === 0,
    select: (list: { candidates: TileCandidate[] }) => list.candidates.filter((c) => !c.pinned),
  })
  const offered = useQuery({
    queryKey: CANDIDATES_KEY,
    queryFn: client.candidates,
    enabled: addTile || (guided && filled === 0),
    select: (list: TileCandidateList) => ({
      usage: (list.usage ?? []).length > 0,
      metrics: (list.metrics ?? []).length > 0 || (list.apps ?? []).length > 0,
    }),
  })
  const starterChecks = useQueries({
    queries: (starters.data ?? [])
      .slice(0, STARTERS_CHECKED)
      .map((c) => candidateTileQuery(client, c, readsSnapshotOnly(c))),
  })
  const pinnable = (starters.data ?? [])
    .slice(0, STARTERS_CHECKED)
    .filter((c, i) => {
      if (!readsSnapshotOnly(c)) return true
      const check = candidateState(starterChecks[i]!, c.data_mode)
      return check.settled && !check.broken
    })
    .slice(0, ROW)
  const pinStarter = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (c: TileCandidate) => client.pin(c.artifact_id, c.query_name),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      void queryClient.invalidateQueries({ queryKey: CANDIDATES_KEY })
      void queryClient.invalidateQueries({ queryKey: MONITORING_KEY })
    },
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const tiles = useQueries({
    queries: list.map((pin) => tileQuery(client, pin)),
  })
  const waiting = list.filter(
    (pin, i) =>
      pin.available &&
      !monitoring?.matches(pin) &&
      !tiles[i]?.data &&
      waitsForApproval(apiErrorCode(tiles[i]?.error)),
  )
  const grouped = waiting.length >= 2 ? new Set(waiting.map((pin) => pin.id)) : new Set<string>()
  const allFailed =
    byAttention &&
    tiles.length > 1 &&
    tiles.every(
      (tile) =>
        tile.isError &&
        !tile.data &&
        tileBlocked(apiErrorCode(tile.error)).title === tileBlocked(undefined).title,
    )
  const arrange = (keys: string[]) => {
    const before = list.map((p) => p.id)
    const ids = keys.flatMap((key) =>
      key === WAITING ? waiting.map((p) => p.id) : before.includes(key) ? [key] : [],
    )
    if (ids.length !== before.length || ids.every((id, i) => id === before[i])) return
    reorder.mutate(ids, {
      onSuccess: () =>
        toast('Layout changed', '', {
          id: 'home-layout',
          action: { label: 'Undo', onClick: () => reorder.mutate(before) },
        }),
    })
  }
  const remove = (pin: HomePin) => {
    if (monitoring?.tracks(pin)) {
      monitoring.confirmUnpin(pin)
      return
    }
    const order = list.map((p) => p.id)
    unpin.mutate(pin, {
      onSuccess: () =>
        toast(`Unpinned “${tileLabel(pin.query_name, pin.query_description)}” from Home`, '', {
          action: {
            label: 'Undo',
            onClick: () =>
              void client
                .repin(pin)
                .then((restored) =>
                  client.reorder(order.map((id) => (id === pin.id ? restored.id : id))),
                )
                .then((data) =>
                  queryClient.setQueryData<HomePinList>(PINS_KEY, (old) => keepValues(data, old)),
                )
                .catch(() => toast.error('Could not put the tile back.')),
          },
        }),
      onError: () => toast.error('Could not remove the tile. Try again.'),
    })
  }
  const cells = list.flatMap((pin, index) => {
    if (grouped.has(pin.id)) {
      if (pin.id !== waiting[0]?.id) return []
      return [
        {
          key: WAITING,
          label: waitingTitle(waiting.length),
          node: (
            <MetricTileNotice
              title={waitingTitle(waiting.length)}
              hint={
                isAdmin
                  ? 'Their numbers show once you approve each artifact’s live data.'
                  : 'An admin approves each artifact’s live data before its numbers show.'
              }
              action={
                isAdmin ? (
                  <ReviewButton href={reviewHref(waiting.map((p) => p.artifact_id))} />
                ) : undefined
              }
            />
          ),
        },
      ]
    }
    return [
      {
        key: pin.id,
        label: tileLabel(pin.query_name, pin.query_description),
        node: (
          <PinnedTile
            client={client}
            pin={pin}
            data={tiles[index]!}
            isAdmin={isAdmin}
            brand={brand}
            onRemove={remove}
            shaped={byAttention}
            sameName={repeated.has(nameKey(tileLabel(pin.query_name, pin.query_description)))}
          />
        ),
      },
    ]
  })
  const matchedPins = new Set(
    list.filter((pin) => monitoring?.matchesSearch(pin)).map((pin) => pin.id),
  )
  const shownCells = cells.filter(
    (cell) => matchesAllTerms([cell.label], numberSearch) || matchedPins.has(cell.key),
  )
  const shownExtras = monitoredExtras
  const shownSuggested = suggested.filter((item) => matchesAllTerms([item.label], numberSearch))
  const sectionFailed =
    allFailed && !editing && shownExtras.length === 0 && shownSuggested.length === 0
  const openedReport = suggested.find((item) => item.key === report)
  const noneYet = (
    <SectionEmpty
      icon={<ChartLine />}
      title="No numbers pinned yet"
      action={
        <Button variant="secondary" size="small" onClick={() => setAdding(true)}>
          Add a number
        </Button>
      }
    >
      Pin the numbers you check every day and they stay live here.
    </SectionEmpty>
  )
  const addNumber = (
    <MetricTileAdd
      label="Add a number"
      hint={addTileHint(!!offered.data?.usage, !!offered.data?.metrics)}
      onClick={() => setAdding(true)}
    />
  )
  const numbersSettled =
    !pins.isPending && tiles.every((tile) => !tile.isPending) && (!monitoring || monitoring.settled)
  const stable = useSettledHeight<HTMLDivElement>('numbers', numbersSettled)
  const [loadingCells] = useState(() =>
    Math.min(Math.max(lastShape('numbers:cells') ?? ROW, 1), ROW),
  )
  useEffect(() => {
    if (!numbersSettled || numberSearch) return
    const grid = filled > 0 ? stable.ref.current?.querySelector('.metric-tile-grid') : null
    rememberShape('numbers:cells', grid ? Math.min(Math.max(grid.children.length, 1), ROW) : ROW)
  }, [numbersSettled, numberSearch, filled, addTile, stable.ref])
  return (
    <div ref={stable.ref} style={stable.style}>
      <LandingSection
        id={NUMBERS_ID}
        title="Your numbers"
        aside={
          <>
            {monitoring && (filled > 0 || !!numberSearch) && (
              <NumberSearch q={numberSearch} onCommit={monitoring.onSearch} />
            )}
            {monitoring?.controls}
            {(filled > 0 || !!numberSearch) &&
              (canAdd ? (
                <Button
                  variant="invisible"
                  size="small"
                  aria-label="Add numbers"
                  onClick={() => setAdding(true)}
                >
                  <Plus size={14} aria-hidden />
                  Add
                </Button>
              ) : (
                <Button variant="invisible" size="small" onClick={() => setAdding(true)}>
                  <Pencil size={14} aria-hidden />
                  Edit numbers
                </Button>
              ))}
          </>
        }
      >
        {monitoring?.status}
        {numberSearch &&
          monitoring?.settled &&
          !pins.isPending &&
          !pins.isError &&
          shownCells.length === 0 &&
          shownExtras.length === 0 &&
          shownSuggested.length === 0 && (
            <StateView
              state="nothing_found"
              message="No numbers match."
              action={
                <ButtonInline color="link" onClick={() => monitoring?.onSearch('')}>
                  Clear search
                </ButtonInline>
              }
            />
          )}
        {pins.isPending ||
        (monitoring &&
          !monitoring.settled &&
          (filled === 0 ||
            (numberSearch &&
              shownCells.length + shownExtras.length + shownSuggested.length === 0))) ? (
          <MetricTileGrid label="Your numbers">
            {Array.from({ length: loadingCells }, (_, i) => (
              <MetricTile key={i} label="Loading" state={{ kind: 'loading' }} />
            ))}
          </MetricTileGrid>
        ) : pins.isError ? (
          <SectionFailed title="Your numbers didn’t load" onRetry={() => void pins.refetch()} />
        ) : sectionFailed ? (
          <SectionFailed
            title="Your numbers didn’t load"
            onRetry={() => tiles.forEach((tile) => void tile.refetch())}
          />
        ) : filled === 0 && numberSearch ? null : filled === 0 ? (
          guided ? (
            <SuggestedNumbers
              client={client}
              candidates={starters.data ?? []}
              shown={ROW - 1}
              busy={pinStarter.isPending}
              onPin={(c) => pinStarter.mutate(c)}
              more={addNumber}
              fallback={noneYet}
            />
          ) : (
            <>
              {noneYet}
              {pinnable.length > 0 && (
                <MetricTileGrid label="Numbers you could pin">
                  {pinnable.map((c) => (
                    <MetricTileNotice
                      key={`${c.artifact_id}:${c.query_name}`}
                      title={tileLabel(c.query_name, c.description)}
                      hint={c.artifact_title ?? 'Artifact'}
                      action={
                        <Button
                          variant="secondary"
                          size="small"
                          disabled={pinStarter.isPending}
                          onClick={() => pinStarter.mutate(c)}
                        >
                          Pin
                        </Button>
                      }
                    />
                  ))}
                </MetricTileGrid>
              )}
            </>
          )
        ) : (
          <LandingArrange
            kind="tiles"
            label="Your numbers"
            items={shownCells}
            editing={editing && cells.length > 1 && !numberSearch}
            onReorder={arrange}
            trailing={
              <>
                {shownExtras.map((cell) => (
                  <Fragment key={cell.key}>{cell.node}</Fragment>
                ))}
                {shownSuggested.map((n) => (
                  <MetricTileSuggested
                    key={n.key}
                    label={n.label}
                    value={n.value}
                    href={n.href}
                    at={n.at}
                    change={n.change && { ...n.change, tone: 'neutral' }}
                    stale={n.stale}
                    tag={reportTag(agents?.find((agent) => agent.id === n.agentId)?.name)}
                    onOpen={byAttention ? () => setReport(n.key) : undefined}
                    note={byAttention ? n.headline : undefined}
                    track={REPORT_TRACK}
                    tagHint={
                      n.stale
                        ? n.staleWhy === 'running'
                          ? 'The latest run hasn’t finished yet, so this is from the last report that did'
                          : 'The latest run failed, so this is from the last report that finished'
                        : 'From your agent’s latest report. Pin a number to keep it live.'
                    }
                  />
                ))}
                {addTile && addNumber}
              </>
            }
          />
        )}
        {byAttention && (
          <ReportNumberPanel
            number={openedReport ?? null}
            agentName={
              agents?.find((agent) => agent.id === openedReport?.agentId)?.name ?? 'Your agent'
            }
            onClose={() => setReport(null)}
            brand={brand}
            canChat={!!onTrack}
          />
        )}
        <AddTileDialog
          open={adding}
          client={client}
          full={list.length >= limit}
          onClose={() => setAdding(false)}
          brand={brand}
          onTrack={onTrack}
        />
      </LandingSection>
    </div>
  )
}
