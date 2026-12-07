import { Button, ButtonInline } from '@keboola/design'
import { RotateCw } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ApiError, unwrap } from '../../api/errors'
import {
  AppLink,
  ConfirmAction,
  KindTile,
  ListRow,
  OverflowMenu,
  ResourcePicker,
  StateView,
  StatusMark,
  Timestamp,
  matchesAllTerms,
  DebouncedSearchInput,
  QUICK_FILTER_THRESHOLD,
  type OverflowMenuItem,
  type StatusTone,
} from '../../patterns'
import { askInChat } from '../../patterns/askHandoff'
import { DeltaChip } from '../../patterns/DeltaChip'
import { LandingList } from '../../patterns/LandingPage'
import { MetricTile, type MetricStatus, type MetricTileState } from '../../patterns/MetricTile'
import { ProseBlock } from '../../patterns/ProseView'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SHARING_LABEL } from '../../patterns/sharing'
import { TileFigure, periodLabel, periodName, rangeOf } from '../../patterns/TileFigure'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { toast } from '../../patterns/toast'
import {
  calm,
  changeOf,
  formatValue,
  nameKey,
  planOf,
  repeatedNames,
  tileLabel,
  tileStatus,
  tileView,
  type QueryResult,
} from './tileView'
import { TellSomeone } from './TellSomeone'
import { appHref } from './appTiles'
import { metricHref } from './metricTiles'
import { PINS_KEY, type HomePin, type HomePinList } from './api'
import { HOME_ITEM_NUMBER } from './homeEvents'
import { currentBrand } from '../../brand'

type Source = components['schemas']['MonitoringSourceOut']
type Observation = components['schemas']['MonitoringObservationOut']
type Indicator = components['schemas']['MonitoringIndicatorOut']
type SetRow = components['schemas']['MonitoringSetOut']
type Finding = components['schemas']['MonitoringFindingOut']
type Evaluation = components['schemas']['MonitoringEvaluationOut']
type Entry = { set: SetRow; indicator: Indicator }
type PinRemoval = {
  name: string
  pinId?: string
  setId?: string
  unsure?: boolean
  followedIn?: string
}
type Opened = {
  set: SetRow
  indicator?: Indicator
  finding?: Finding
  evaluation?: Evaluation | null
  followed?: boolean
}
export const MONITORING_KEY = ['home-dashboard', 'monitoring'] as const

function sourceHref(source: Source) {
  if (source.kind === 'usage') return undefined
  if (source.kind === 'app') return appHref(source.app ?? '')
  return source.kind === 'artifact'
    ? `/artifacts/${encodeURIComponent(source.artifact_id ?? '')}`
    : metricHref(source.metric_id ?? '')
}

const sourceLinkLabel = (source: Source) =>
  source.kind === 'metric' ? 'Open metric' : source.kind === 'app' ? 'Open app' : 'Open artifact'

export function monitoringSourceKey(source: Source): string {
  return JSON.stringify(
    source.kind === 'metric'
      ? ['metric', source.metric_id]
      : source.kind === 'usage'
        ? ['usage', source.key]
        : source.kind === 'app'
          ? ['app', source.app, source.metric]
          : ['artifact', source.artifact_id, source.query_name],
  )
}

function pinSource(pin: HomePin): Source {
  if (pin.kind === 'usage') return { kind: 'usage', key: pin.query_name }
  if (pin.kind === 'app') return { kind: 'app', app: pin.artifact_id, metric: pin.query_name }
  return pin.kind === 'metric'
    ? { kind: 'metric', metric_id: pin.query_name }
    : { kind: 'artifact', artifact_id: pin.artifact_id, query_name: pin.query_name }
}

function verification(observation?: Observation) {
  const status = observation?.verification?.status
  return ['verified', 'verified_narrowed'].includes(status ?? '')
    ? 'Verified'
    : status === 'lapsed'
      ? 'Verification lapsed'
      : 'Unverified'
}

function observationFor(entry: Entry) {
  const evaluation = entry.set.evaluation
  return (evaluation?.result ?? evaluation?.last_known)?.observations.find(
    (row) => row.indicator_id === entry.indicator.id,
  )
}

function observationTime(entry: Entry) {
  const observation = observationFor(entry)
  if (!observation) return -Infinity
  const evaluation = entry.set.evaluation
  for (const value of [
    observation.refreshed_at,
    evaluation?.result?.evaluated_at,
    evaluation?.finished_at,
    evaluation?.created_at,
  ]) {
    const time = Date.parse(value ?? '')
    if (Number.isFinite(time)) return time
  }
  return -Infinity
}

function hasNumericObservation(entry: Entry) {
  const observation = observationFor(entry)
  return (
    observation?.status !== 'unavailable' &&
    typeof observation?.value === 'number' &&
    Number.isFinite(observation.value)
  )
}

const FIRST_OF_MONTH = /^\d{4}-\d{2}-01(?:[ T]00:00(?::00(?:\.0+)?)?(?:Z|[+-]00:?00)?)?$/

function observationResult(observation: Observation): QueryResult | undefined {
  const value = observation.value
  if (observation.status === 'unavailable' || typeof value !== 'number' || !Number.isFinite(value))
    return undefined
  const unit = observation.unit ?? null
  const target = observation.target ?? null
  const good = observation.good ?? null
  const points = observation.series ?? []
  const last = points[points.length - 1]
  const series =
    last && observation.period && last.period !== observation.period
      ? [...points, { period: observation.period, value }]
      : points
  const monthly = series.every((point) => FIRST_OF_MONTH.test(point.period))
  const rows =
    series.length > 1
      ? series.map((point) => ({
          period: monthly ? point.period.slice(0, 7) : point.period,
          value: point.value,
          unit,
          target,
          good,
        }))
      : [{ value, previous: observation.previous ?? null, target, good, unit }]
  return {
    columns: Object.keys(rows[0]!),
    rows,
    row_count: rows.length,
    truncated: false,
    mode: 'monitoring',
    name: observation.name,
    refreshed_at: observation.refreshed_at,
  }
}

function emptyState(entry: Entry, observation?: Observation, recheck?: ReactNode): MetricTileState {
  const latest = entry.set.latest_evaluation
  if (entry.set.enabled === false)
    return {
      kind: 'unavailable',
      quiet: true,
      title: 'Checks paused',
      message: `“${entry.set.name}” isn’t checking its numbers right now.`,
    }
  if (latest?.status === 'queued' || latest?.status === 'running')
    return {
      kind: 'unavailable',
      quiet: true,
      title: 'Checking now',
      message: 'The number shows here when the check finishes.',
    }
  if (latest?.status === 'failed')
    return {
      kind: 'unavailable',
      title: 'Last check failed',
      message: 'Open it to see what went wrong.',
      action: recheck,
    }
  if (observation?.status === 'unavailable')
    return {
      kind: 'unavailable',
      title: 'Couldn’t read this number',
      message: 'Open it to see what went wrong.',
      action: recheck,
    }
  const next = entry.set.next_due_at
  if (entry.set.evaluation?.outdated)
    return {
      kind: 'unavailable',
      quiet: true,
      title: 'Out of date',
      message: next ? (
        <>
          Its data or access changed after the last check. Next check{' '}
          <Timestamp value={next} mode="relative" />.
        </>
      ) : (
        `Its data or access changed after the last check. It shows again after the next check of “${entry.set.name}”.`
      ),
      action: recheck,
    }
  return {
    kind: 'unavailable',
    quiet: true,
    title: 'Not checked yet',
    message: next ? (
      <>
        Next check <Timestamp value={next} mode="relative" />.
      </>
    ) : (
      `It shows here after the next check of “${entry.set.name}”.`
    ),
  }
}

function assessmentFor(entry: Entry) {
  return entry.set.evaluation?.result?.assessments.find(
    (row) => row.indicator_id === entry.indicator.id,
  )
}

function comparisons(observation?: Observation) {
  if (typeof observation?.value !== 'number') return {}
  const compare = (target: boolean) =>
    changeOf(observation.value!, {
      previous: target ? null : (observation.previous ?? null),
      target: target ? (observation.target ?? null) : null,
      good: observation.good ?? null,
      unit: observation.unit ?? null,
      series: !!observation.series?.length,
    })
  return { target: compare(true), previous: compare(false) }
}

interface MonitoringSurface {
  matches: (pin: HomePin) => boolean
  tracks: (pin: HomePin) => boolean
  followedOnly: (pin: HomePin) => boolean
  attention: (pin: HomePin) => boolean
  matchesSearch: (pin: HomePin) => boolean
  decoration: (pin: HomePin) => ReactNode
  describeFinding: (findingId: string) => DescribedFinding | undefined
  findingFor: (pin: HomePin) => (DescribedFinding & { id: string }) | undefined
  opener: (pin: HomePin, status?: MetricStatus) => (() => void) | undefined
  confirmUnpin: (pin: HomePin) => void
  openFinding: (findingId: string, draft?: boolean) => void
  dismissFinding: (findingId: string) => void
  findingSettled: (findingId: string) => boolean
  busy: boolean
  extras: (
    pins: HomePin[],
    shaped?: boolean,
  ) => Array<{ key: string; label: string; node: ReactNode }>
  controls: ReactNode
  followSets: () => void
  status: ReactNode
  search: string
  onSearch: (search: string) => void
  settled: boolean
}
export interface DescribedFinding {
  name: string
  headline: string
  severity: string
  settled: boolean
}

const readable = (name: string) =>
  /^[a-z0-9]+(_[a-z0-9]+)+$/.test(name)
    ? (name.charAt(0).toUpperCase() + name.slice(1)).replace(/_/g, ' ')
    : name

const fineSeries = (series: { value: number }[] | null | undefined, unit: string | null) =>
  unit === '%' && (series ?? []).some((point) => !Number.isInteger(point.value))

export function askQuestion(
  brand: string,
  name: string,
  checkName: string,
  headline: string | null,
): string {
  const where = checkName && checkName !== name ? ` in “${checkName}”` : ''
  return headline
    ? `What’s behind “${name}”? ${brand}’s last check of it${where} said: ${headline.trim().replace(/[.!?]+$/, '')}.`
    : `How is “${name}” doing? ${brand} checks it${where}.`
}

function Facts({ items }: { items: ReactNode[] }) {
  return (
    <span className="number-panel__facts tw:text-sm tw:text-muted-foreground">
      <span className="number-panel__facts-row">
        {items
          .filter((item) => item !== null && item !== undefined && item !== false)
          .map((item, index) => (
            <span key={index} className="tw:inline-flex tw:items-center">
              <span aria-hidden="true" className="number-panel__dot">
                ·
              </span>
              <span>{item}</span>
            </span>
          ))}
      </span>
    </span>
  )
}

function PanelChart({
  series,
  target,
  unit,
  alert,
  label,
}: {
  series: { period: string; value: number }[]
  target: number | null
  unit: string | null
  alert: boolean
  label: string
}) {
  const values = series.map((point) => point.value)
  const fine = fineSeries(series, unit)
  const range = rangeOf(values)
  return (
    <figure className="tw:m-0" aria-label={label}>
      <TileFigure
        wide
        alert={alert}
        data={{
          shape: 'rate',
          values,
          periods: series.map((point) => point.period),
          display: values.map((value) => formatValue(value, unit, fine)),
          target,
          caption: [
            range
              ? `Usual range ${formatValue(range.low, unit, fine)}–${formatValue(range.high, unit, fine)}`
              : undefined,
            target === null ? undefined : `Goal ${formatValue(target, unit, fine)}`,
          ]
            .filter(Boolean)
            .join(' · '),
        }}
      />
    </figure>
  )
}

const HOME_SET_PREFIX = 'iset_home_'

const MonitoringContext = createContext<MonitoringSurface | null>(null)
export const useMonitoringHome = () => useContext(MonitoringContext)

type MonitoringQuery = {
  numbers?: string
  cursor?: string
  finding?: string
  set?: string
  number?: string
}

export function MonitoringHome({
  api,
  enabled,
  onAsk,
  brand = currentBrand().full,
  viewerId,
  query,
  onQuery,
  children,
}: {
  api: ApiClient
  enabled: boolean
  onAsk?: (text: string) => void
  brand?: string
  viewerId?: string
  query: MonitoringQuery
  onQuery: (patch: MonitoringQuery) => void
  children: ReactNode
}) {
  const cache = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<PinRemoval | null>(null)
  const [shownName, setShownName] = useState<string>()
  const [shownPin, setShownPin] = useState<string>()
  const [shownStatus, setShownStatus] = useState<MetricStatus>()
  const [telling, setTelling] = useState(false)
  const tellOnOpen = useRef(false)
  const [expanded, setExpanded] = useState(false)
  const [checkFilter, setCheckFilter] = useState('')
  const [selected, setSelected] = useState<{
    setId: string
    indicatorId: string
    displayName?: string
  } | null>(null)
  const cursor = query.cursor
  const linkedNumber = query.number?.includes('.')
    ? {
        setId: query.number.slice(0, query.number.lastIndexOf('.')),
        indicatorId: query.number.slice(query.number.lastIndexOf('.') + 1),
      }
    : null
  const localSelection =
    query.finding || query.set
      ? null
      : !linkedNumber ||
          (selected?.setId === linkedNumber.setId &&
            selected.indicatorId === linkedNumber.indicatorId)
        ? selected
        : { ...linkedNumber, displayName: undefined as string | undefined }
  const brief = useQuery({
    queryKey: [...MONITORING_KEY, cursor, query.numbers],
    enabled,
    queryFn: async () => {
      try {
        return await unwrap(
          api.GET('/api/v1/monitoring/brief', {
            params: {
              query: {
                query: query.numbers ?? '',
                limit: 25,
                client_id: 'home',
                ...(cursor ? { cursor } : {}),
              },
            },
          }),
        )
      } catch (error) {
        if (error instanceof ApiError && (error.status === 404 || error.status === 501)) return null
        throw error
      }
    },
    retry: false,
    staleTime: 30_000,
    refetchInterval: (query) =>
      !enabled
        ? false
        : query.state.data?.data.some((set) =>
              ['queued', 'running'].includes(set.latest_evaluation?.status ?? ''),
            )
          ? 2_000
          : 60_000,
  })
  const linked = useQuery({
    queryKey: [
      ...MONITORING_KEY,
      'detail',
      query.finding,
      query.set,
      localSelection?.setId,
      localSelection?.indicatorId,
    ],
    enabled: enabled && !!(query.finding || query.set || localSelection),
    queryFn: async (): Promise<Opened> => {
      let finding: Finding | undefined
      if (query.finding) {
        const page = await unwrap(
          api.GET('/api/v1/monitoring/findings', {
            params: { query: { finding_id: query.finding, limit: 1 } },
          }),
        )
        finding = page.data[0]
        if (!finding) throw new Error('Finding unavailable')
      }
      const set = await unwrap(
        api.GET('/api/v1/monitoring/sets/{set_id}', {
          params: { path: { set_id: finding?.set_id ?? query.set ?? localSelection!.setId } },
        }),
      )
      const evaluationId = finding?.evaluation_id ?? set.current_evaluation_id
      const [selection, evaluation] = await Promise.all([
        unwrap(api.GET('/api/v1/monitoring/selection')),
        evaluationId === set.evaluation?.id
          ? set.evaluation
          : evaluationId
            ? unwrap(
                api.GET('/api/v1/monitoring/evaluations/{evaluation_id}', {
                  params: { path: { evaluation_id: evaluationId } },
                }),
              )
            : undefined,
      ])
      return {
        set: { ...set, following_set: selection.set_ids.includes(set.id) },
        finding,
        evaluation,
        indicator: (() => {
          const indicator = set.indicators?.find(
            (row) => row.id === (finding?.indicator_id ?? localSelection?.indicatorId),
          )
          return indicator
            ? { ...indicator, name: localSelection?.displayName ?? indicator.name }
            : undefined
        })(),
        followed:
          selection.set_ids.includes(set.id) ||
          (set.indicators ?? []).some((row) => selection.indicator_ids.includes(row.id)),
      }
    },
    retry: false,
    refetchInterval: (query) =>
      ['queued', 'running'].includes(query.state.data?.set.latest_evaluation?.status ?? '')
        ? 2_000
        : 60_000,
  })
  const detailOpen = !!(query.finding || query.set || localSelection)
  const opened = detailOpen && !linked.isError ? (linked.data ?? null) : null
  const panelKey = query.finding ?? query.set ?? localSelection?.indicatorId ?? null
  const tellButton = useRef<HTMLButtonElement>(null)
  const openFindingId = linked.data?.finding?.status === 'open' ? linked.data.finding.id : null
  useEffect(() => {
    setTelling(tellOnOpen.current && !!openFindingId)
    if (openFindingId) tellOnOpen.current = false
    setExpanded(false)
    setCheckFilter('')
  }, [panelKey, openFindingId])
  const ownerArtifact =
    opened?.indicator?.source.kind === 'artifact' ? opened.indicator.source.artifact_id : undefined
  const owner = useQuery({
    queryKey: ['home-dashboard', 'artifact-owner', ownerArtifact],
    enabled: !!ownerArtifact && telling,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { data } = await unwrap(
        api.GET('/api/artifacts', {
          params: { query: { id: ownerArtifact!, limit: 1, include_trashed: false } },
        }),
      )
      const row = data[0]
      return row?.owner_user_id && row.owner_user_id === viewerId
        ? null
        : row?.owner_name?.trim() || null
    },
  })
  const sets = useQuery({
    queryKey: [...MONITORING_KEY, 'available'],
    enabled: enabled && adding,
    queryFn: async () => {
      const [list, selection] = await Promise.all([
        unwrap(api.GET('/api/v1/monitoring/sets', { params: { query: { limit: 100 } } })),
        unwrap(api.GET('/api/v1/monitoring/selection')),
      ])
      if (!list.has_more || !list.data.some((row) => row.id.startsWith(HOME_SET_PREFIX)))
        return { ...list, following: new Set(selection.set_ids) }
      const next = await unwrap(
        api.GET('/api/v1/monitoring/sets', {
          params: { query: { limit: 1, cursor: btoa(String(list.data.length)) } },
        }),
      )
      return {
        ...list,
        data: [...list.data, ...next.data],
        has_more: next.has_more,
        following: new Set(selection.set_ids),
      }
    },
  })
  const mutation = useMutation({
    mutationFn: async (action: {
      kind: 'follow' | 'evaluate' | 'acknowledge' | 'snooze'
      id: string
      revision?: number
      selected?: boolean
      indicator?: boolean
      message?: string
    }) => {
      if (action.kind === 'follow')
        return unwrap(
          api.PUT('/api/v1/monitoring/selection', {
            body: {
              ...(action.indicator ? { indicator_id: action.id } : { set_id: action.id }),
              selected: !!action.selected,
            },
          }),
        )
      if (action.kind === 'evaluate')
        return unwrap(
          api.POST('/api/v1/monitoring/sets/{set_id}/evaluate', {
            params: { path: { set_id: action.id } },
            body: { request_id: crypto.randomUUID() },
          }),
        )
      if (action.kind === 'acknowledge')
        return unwrap(
          api.POST('/api/v1/monitoring/findings/{finding_id}/acknowledge', {
            params: { path: { finding_id: action.id } },
            body: { attention_revision: action.revision! },
          }),
        )
      return unwrap(
        api.PUT('/api/v1/monitoring/findings/{finding_id}/snooze', {
          params: { path: { finding_id: action.id } },
          body: {
            attention_revision: action.revision!,
            until: new Date(Date.now() + 24 * 60 * 60_000).toISOString(),
          },
        }),
      )
    },
    onSuccess: (_data, action) => {
      void cache.invalidateQueries({ queryKey: MONITORING_KEY })
      void cache.invalidateQueries({ queryKey: PINS_KEY })
      toast(action.message ?? 'Monitoring updated')
    },
    onError: () => toast('Could not update monitoring. Try again or refresh.', 'error'),
  })
  const removePins = useMutation({
    mutationFn: async (target: PinRemoval) =>
      target.pinId
        ? unwrap(
            api.DELETE('/api/me/home/pins/{pin_id}', {
              params: { path: { pin_id: target.pinId } },
            }),
          )
        : unwrap(
            api.PUT('/api/v1/monitoring/selection', {
              body: { set_id: target.setId!, selected: false },
            }),
          ),
    onSuccess: (_result, target) => {
      void cache.invalidateQueries({ queryKey: MONITORING_KEY })
      void cache.invalidateQueries({ queryKey: PINS_KEY })
      setRemoving(null)
      close()
      toast(
        target.followedIn
          ? `Unpinned “${target.name}”. You still follow “${target.followedIn}”.`
          : 'Unpinned numbers and stopped their automatic tracking',
      )
    },
    onError: () =>
      toast('Could not unpin the numbers. Refresh your indicators and try again.', 'error'),
  })
  useEffect(() => {
    if (!opened?.finding) return
    const finding = opened.finding
    void unwrap(
      api.POST('/api/v1/monitoring/deliveries', {
        body: {
          client_id: 'home',
          findings: [{ finding_id: finding.id, attention_revision: finding.attention_revision }],
        },
      }),
    ).catch(() => undefined)
  }, [api, opened?.finding])
  const kinds = useMemo(() => {
    const pickable = (row: { id: string; name: string; scope: string }) => ({
      id: row.id,
      kind: 'set',
      name: row.name,
      meta: row.scope === 'shared' ? SHARING_LABEL.groups : SHARING_LABEL.private,
    })
    const ownHome = (row: { id: string }) => row.id.startsWith(HOME_SET_PREFIX)
    return [
      {
        key: 'set',
        label: 'Number sets',
        glyph: 'metric' as const,
        items: (sets.data?.data ?? []).filter((row) => !ownHome(row)).map(pickable),
        search: sets.data?.has_more
          ? async (term: string, offset = 0) => {
              const result = await unwrap(
                api.GET('/api/v1/monitoring/sets', {
                  params: {
                    query: {
                      query: term,
                      limit: 25,
                      ...(offset ? { cursor: btoa(String(offset)) } : {}),
                    },
                  },
                }),
              )
              return {
                items: result.data.filter((row) => !ownHome(row)).map(pickable),
                total: result.total,
                nextOffset: result.has_more ? offset + result.data.length : null,
              }
            }
          : undefined,
      },
    ]
  }, [api, sets.data])
  const alreadyFollowed = useCallback(
    (item: { id: string }) => (sets.data?.following.has(item.id) ? 'Following' : null),
    [sets.data],
  )
  const groups = new Map<string, Entry[]>()
  for (const set of brief.data?.data ?? [])
    for (const indicator of set.indicators ?? []) {
      const key = monitoringSourceKey(indicator.source)
      groups.set(key, [...(groups.get(key) ?? []), { set, indicator }])
    }
  const forPin = (pin: HomePin) => {
    const source = pinSource(pin)
    return [...groups.values()]
      .flat()
      .filter(
        (entry) =>
          entry.indicator.source.home_pin_id === pin.id ||
          monitoringSourceKey(entry.indicator.source) === monitoringSourceKey(source),
      )
  }
  const followedIn = (pin: HomePin) => {
    const entries = forPin(pin)
    return entries.length > 0 &&
      !entries.some((entry) => entry.indicator.source.home_pin_id === pin.id)
      ? entries[0]?.set.name
      : undefined
  }
  const returnTo = useRef<HTMLElement | null>(null)
  const remember = () => {
    const active = document.activeElement
    if (returnTo.current?.isConnected) return
    returnTo.current =
      active instanceof HTMLElement && !active.closest('[role="dialog"]') ? active : null
  }
  const openEntry = (entry: Entry, displayName?: string, status?: MetricStatus, pinId?: string) => {
    remember()
    setShownPin(pinId)
    setShownStatus(status)
    const open = (brief.data?.findings ?? []).filter(
      (row) => row.indicator_id === entry.indicator.id && row.status === 'open',
    )
    const finding = open.find((row) => !row.acknowledged && !row.snoozed) ?? open[0]
    setShownName(displayName)
    onQuery({
      finding: finding?.id,
      set: undefined,
      number: finding ? undefined : `${entry.set.id}.${entry.indicator.id}`,
    })
    setSelected(
      finding ? null : { setId: entry.set.id, indicatorId: entry.indicator.id, displayName },
    )
  }
  const tileCheck = (entry: Entry, displayName?: string, named = false) => {
    const observation = observationFor(entry)
    const assessment = assessmentFor(entry)
    const evaluation = entry.set.evaluation
    const latest = entry.set.latest_evaluation
    const paused = entry.set.enabled === false
    const checking = latest?.status === 'queued' || latest?.status === 'running'
    const failed = latest?.status === 'failed'
    const attention = !paused && !evaluation?.outdated && assessment?.status === 'attention'
    const alias =
      displayName &&
      displayName !== entry.indicator.name &&
      query.numbers &&
      matchesAllTerms(entry.indicator.name, query.numbers)
        ? `${entry.indicator.name} · `
        : ''
    const state = paused
      ? 'Checks paused'
      : evaluation?.outdated
        ? 'Out of date'
        : observation?.status === 'stale' || evaluation?.data_stale
          ? 'Last check used stale data'
          : observation?.status === 'unavailable'
            ? 'Couldn’t read this number at the last check'
            : null
    const lead = attention
      ? assessment.headline
      : (state ??
        assessment?.headline ??
        (checking ? 'Checking now' : failed ? 'Last check failed' : 'Not checked yet'))
    const notes = [
      attention && state,
      failed && assessment && 'Last check failed',
      checking && assessment && 'Checking again',
    ].filter(Boolean)
    const text = `${alias}${named || entry.set.scope === 'shared' ? `${entry.set.name}: ` : ''}${[lead, ...notes].join(' · ')}`
    const problem = paused
      ? 'Checks paused'
      : failed && !checking
        ? 'Last check failed'
        : observation?.status === 'unavailable'
          ? 'Couldn’t read this number at the last check'
          : null
    return (
      <p
        className="metric-tile__why"
        data-problem={problem ? '' : undefined}
        key={entry.indicator.id}
      >
        <ButtonInline
          variant="link-reverse"
          color="muted"
          className="metric-tile__why-link tw:relative tw:z-10 tw:text-left tw:focus-visible:ring-inset"
          title={text}
          onClick={() => openEntry(entry, alias ? entry.indicator.name : displayName)}
        >
          <span className="metric-tile__check-full">{text}</span>
          {problem && <span className="metric-tile__check-problem">{problem}</span>}
        </ButtonInline>
      </p>
    )
  }
  const needsAttention = (entries: Entry[]) =>
    entries.some((entry) => {
      if (entry.set.enabled === false || entry.set.evaluation?.outdated) return false
      return assessmentFor(entry)?.status === 'attention'
    })
  const openHeadline = (entries: Entry[]) => {
    const candidates = (brief.data?.findings ?? []).filter(
      (row) =>
        entries.some(
          (entry) =>
            entry.indicator.id === row.indicator_id &&
            hasNumericObservation(entry) &&
            needsAttention([entry]),
        ) && row.status === 'open',
    )
    const finding = candidates.find((row) => !row.acknowledged && !row.snoozed) ?? candidates[0]
    const owner = finding && entries.find((entry) => entry.indicator.id === finding.indicator_id)
    return finding && owner ? { headline: finding.headline, entry: owner } : undefined
  }
  const recheck = (entries: Entry[]) => {
    const sets = [
      ...new Map(
        entries
          .filter((entry) => entry.set.capabilities.evaluate && entry.set.enabled !== false)
          .map((entry) => [entry.set.id, entry.set]),
      ).values(),
    ]
    return sets.length > 0 ? (
      <Button
        variant="secondary"
        size="small"
        onClick={() =>
          sets.forEach((set) =>
            mutation.mutate({
              kind: 'evaluate',
              id: set.id,
              message: `Checking “${set.name}” again`,
            }),
          )
        }
      >
        <RotateCw size={14} aria-hidden />
        Check again
      </Button>
    ) : undefined
  }
  const partial = !brief.isSuccess || !!brief.data?.has_more || !!cursor || !!query.numbers?.trim()
  const surface: MonitoringSurface = {
    matches: () => true,
    tracks: (pin) => partial || forPin(pin).length > 0,
    followedOnly: (pin) => !partial && !!followedIn(pin),
    attention: (pin) => needsAttention(forPin(pin)),
    findingSettled: (findingId) => {
      const finding = brief.data?.findings.find((row) => row.id === findingId)
      return !!(finding && (finding.acknowledged || finding.snoozed || finding.status !== 'open'))
    },
    busy: mutation.isPending,
    dismissFinding: (findingId) => {
      const finding = brief.data?.findings.find((row) => row.id === findingId)
      if (!finding) return
      mutation.mutate({
        kind: 'acknowledge',
        id: finding.id,
        revision: finding.attention_revision,
        message: `Marked as not a problem. ${brand} tells you again if it changes.`,
      })
    },
    openFinding: (findingId, draft = false) => {
      remember()
      setShownName(surface.describeFinding(findingId)?.name)
      setSelected(null)
      tellOnOpen.current = draft
      onQuery({ finding: findingId, set: undefined })
    },
    confirmUnpin: (pin) =>
      setRemoving({
        pinId: pin.id,
        name: tileLabel(pin.query_name, pin.query_description),
        unsure: forPin(pin).length === 0,
        followedIn: partial ? undefined : followedIn(pin),
      }),
    opener: (pin, status) => {
      const entries = forPin(pin)
      const found = surface.findingFor(pin)
      const owner = found
        ? brief.data?.findings.find((row) => row.id === found.id)?.indicator_id
        : undefined
      const entry = entries.find((row) => row.indicator.id === owner) ?? entries[0]
      return entry
        ? () => openEntry(entry, tileLabel(pin.query_name, pin.query_description), status, pin.id)
        : undefined
    },
    describeFinding: (findingId) => {
      const finding = brief.data?.findings.find((row) => row.id === findingId)
      if (!finding) return undefined
      const indicator = brief.data?.data
        .flatMap((set) => set.indicators ?? [])
        .find((row) => row.id === finding.indicator_id)
      const pinId = indicator?.source.home_pin_id
      const pin = pinId
        ? cache.getQueryData<HomePinList>(PINS_KEY)?.pins.find((row) => row.id === pinId)
        : undefined
      const name = pin
        ? tileLabel(pin.query_name, pin.query_description)
        : indicator?.name && readable(indicator.name)
      return name
        ? {
            name,
            headline: finding.headline,
            severity: finding.severity,
            settled: !!(finding.acknowledged || finding.snoozed),
          }
        : undefined
    },
    findingFor: (pin) => {
      const ids = new Set(forPin(pin).map((entry) => entry.indicator.id))
      const candidates = (brief.data?.findings ?? []).filter(
        (row) => ids.has(row.indicator_id) && row.status === 'open',
      )
      const ordered = [
        ...candidates.filter((row) => !row.acknowledged && !row.snoozed),
        ...candidates.filter((row) => row.acknowledged || row.snoozed),
      ]
      for (const open of ordered) {
        const described = surface.describeFinding(open.id)
        if (described) return { ...described, id: open.id }
      }
      return undefined
    },
    matchesSearch: (pin) => !!query.numbers?.trim() && forPin(pin).length > 0,
    decoration: (pin) => {
      const entries = forPin(pin)
      if (entries.length)
        return entries.map((entry) =>
          tileCheck(entry, tileLabel(pin.query_name, pin.query_description), entries.length > 1),
        )
      if (query.numbers)
        return (
          <StateView
            state="empty"
            message="Clear search to see this number’s stored assessment."
            action={
              <ButtonInline
                color="link"
                onClick={() => onQuery({ numbers: undefined, cursor: undefined })}
              >
                Clear search
              </ButtonInline>
            }
          />
        )
      if (!brief.isSuccess)
        return (
          <p className="metric-tile__why" aria-hidden>
            &nbsp;
          </p>
        )
      if (brief.data?.has_more || cursor) return null
      return <p className="metric-tile__why">Not checked yet</p>
    },
    extras: (pins, shaped = false) => {
      const pinned = new Set(
        pins.flatMap((pin) => {
          const source = pinSource(pin)
          return source ? [monitoringSourceKey(source)] : []
        }),
      )
      const shown = [...groups.entries()]
        .map(
          ([key, entries]) =>
            [
              key,
              entries.filter(
                (entry) =>
                  !entry.indicator.source.home_pin_id ||
                  pins.some((pin) => pin.id === entry.indicator.source.home_pin_id),
              ),
            ] as const,
        )
        .filter(([, entries]) => entries.length > 0)
        .filter(
          ([key, entries]) =>
            !pinned.has(key) &&
            !entries.some((entry) =>
              pins.some((pin) => pin.id === entry.indicator.source.home_pin_id),
            ),
        )
      const repeated = repeatedNames([
        ...pins.map((pin) => tileLabel(pin.query_name, pin.query_description)),
        ...shown.map(([, entries]) => readable(entries[0]!.indicator.name)),
      ])
      return shown.map(([key, entries]) => {
        const finding = shaped ? openHeadline(entries) : undefined
        const freshest = entries.reduce((latest, candidate) => {
          const candidateHasNumber = hasNumericObservation(candidate)
          const latestHasNumber = hasNumericObservation(latest)
          if (candidateHasNumber !== latestHasNumber) return candidateHasNumber ? candidate : latest
          if (candidateHasNumber) {
            const candidateCurrent = !candidate.set.evaluation?.outdated
            if (candidateCurrent !== !latest.set.evaluation?.outdated)
              return candidateCurrent ? candidate : latest
          }
          return observationTime(candidate) > observationTime(latest) ? candidate : latest
        })
        const entry = finding && hasNumericObservation(finding.entry) ? finding.entry : freshest
        const observation = observationFor(entry)
        const label = readable(entry.indicator.name)
        const result = observation && observationResult(observation)
        const view = result ? tileView(result) : undefined
        const status = entry.set.evaluation?.outdated
          ? undefined
          : tileStatus(view?.state ?? { kind: 'loading' }, needsAttention(entries))
        const headline =
          status?.tone === 'bad' && finding?.entry === entry ? finding.headline : undefined
        const moved =
          !!onAsk &&
          view?.state.kind === 'ready' &&
          (view.state.change?.movement === 'up' || view.state.change?.movement === 'down')
        const failed = entries.filter((item) => item.set.latest_evaluation?.status === 'failed')
        const retry = view && failed.length > 0 ? recheck(failed) : undefined
        const followsSet = !!entry.set.following_set
        return {
          key: `monitoring:${key}`,
          label,
          node: (
            <MetricTile
              track={{ item: HOME_ITEM_NUMBER, kind: 'check' }}
              label={label}
              showSource={repeated.has(nameKey(label))}
              href={sourceHref(entry.indicator.source)}
              onOpen={() => openEntry(entry, label, status)}
              source={entry.set.name}
              updated={observation?.refreshed_at}
              stale={
                !!view && (observation?.status === 'stale' || !!entry.set.evaluation?.outdated)
              }
              staleLabel={entry.set.evaluation?.outdated ? 'Out of date' : undefined}
              status={status}
              state={
                view ? calm(view.state, shaped) : emptyState(entry, observation, recheck([entry]))
              }
              shaped={shaped}
              wide={!!headline}
              finding={headline ? { headline } : undefined}
              onAsk={
                moved
                  ? () =>
                      void askInChat(
                        `Why did “${label}” change? It comes from the “${entry.set.name}” check.`,
                      )
                  : undefined
              }
              removeLabel={followsSet ? 'Stop following this check' : 'Stop following this number'}
              onRemove={() =>
                mutation.mutate({
                  kind: 'follow',
                  id: followsSet ? entry.set.id : entry.indicator.id,
                  indicator: !followsSet,
                  selected: false,
                  message: followsSet
                    ? `Stopped following “${entry.set.name}”`
                    : `Stopped following “${label}”`,
                })
              }
              after={
                view ? (
                  <>
                    {entries.map((item) => tileCheck(item, undefined, entries.length > 1))}
                    {retry && <div className="metric-tile__unavailable-actions">{retry}</div>}
                  </>
                ) : undefined
              }
            />
          ),
        }
      })
    },
    followSets: () => setAdding(true),
    controls: (
      <Button variant="invisible" size="small" onClick={() => setAdding(true)}>
        Follow number sets
      </Button>
    ),
    status: (
      <>
        {brief.isError && (
          <SectionFailed
            title="Monitoring assessments couldn’t be loaded"
            onRetry={() => void brief.refetch()}
          />
        )}
        {brief.data?.has_more && (
          <ButtonInline
            color="link"
            onClick={() => onQuery({ cursor: brief.data?.next_cursor ?? undefined })}
          >
            More monitored sets
          </ButtonInline>
        )}
        {cursor && (
          <ButtonInline color="link" onClick={() => onQuery({ cursor: undefined })}>
            First monitored sets
          </ButtonInline>
        )}
      </>
    ),
    search: query.numbers ?? '',
    onSearch: (value) => onQuery({ numbers: value || undefined, cursor: undefined }),
    settled: !brief.isPending,
  }
  const automaticSet =
    !!opened?.set.indicators?.length &&
    opened.set.indicators.every((row) => !!row.source.home_pin_id)
  const details = opened?.evaluation ?? opened?.set.evaluation
  const observation = (details?.result ?? details?.last_known)?.observations.find(
    (row) => row.indicator_id === (opened?.indicator?.id ?? opened?.finding?.indicator_id),
  )
  const assessment = details?.result?.assessments.find(
    (row) => row.indicator_id === (opened?.indicator?.id ?? opened?.finding?.indicator_id),
  )
  const evidence =
    details?.result?.evidence.filter((item) =>
      (opened?.finding?.evidence ?? assessment?.evidence ?? []).includes(item.id),
    ) ?? []
  const close = () => {
    setSelected(null)
    setShownName(undefined)
    setShownPin(undefined)
    setShownStatus(undefined)
    onQuery({ finding: undefined, set: undefined, number: undefined })
    const back = returnTo.current
    returnTo.current = null
    if (back) requestAnimationFrame(() => back.isConnected && back.focus({ preventScroll: true }))
  }
  const pinnedHere = opened?.indicator?.source.home_pin_id
    ? cache
        .getQueryData<HomePinList>(PINS_KEY)
        ?.pins.find((row) => row.id === opened.indicator?.source.home_pin_id)
    : undefined
  const panelName =
    shownName ??
    (opened?.finding ? surface.describeFinding(opened.finding.id)?.name : undefined) ??
    (pinnedHere ? tileLabel(pinnedHere.query_name, pinnedHere.query_description) : undefined) ??
    (opened?.indicator ? readable(opened.indicator.name) : undefined) ??
    (opened && !opened.finding ? opened.set.name : undefined) ??
    opened?.finding?.headline ??
    'Number'
  const setResult = details?.result
  const wholeSet = !!opened && !opened.indicator && !opened.finding
  const resolvedFinding = opened?.finding?.status === 'resolved' ? opened.finding : undefined
  const openFinding = opened?.finding?.status === 'open' ? opened.finding : undefined
  const briefRow = openFinding
    ? brief.data?.findings.find((row) => row.id === openFinding.id)
    : undefined
  const snoozedUntil = openFinding?.snoozed
    ? openFinding.snoozed_until
    : briefRow?.snoozed
      ? briefRow.snoozed_until
      : null
  const seen = !!(openFinding?.acknowledged ?? briefRow?.acknowledged)
  const findingSeen: ReactNode = snoozedUntil ? (
    <>
      Snoozed until <Timestamp value={snoozedUntil} mode="absolute" />. {brand} reminds you then, or
      sooner if this changes in a way that matters.
    </>
  ) : seen ? (
    `You marked this as seen. ${brand} tells you again if it changes in a way that matters.`
  ) : null
  const panelHeadline = opened?.finding?.headline ?? assessment?.headline ?? null
  const panelExplanationRaw =
    opened?.finding?.explanation ??
    assessment?.explanation ??
    (details?.outdated
      ? observation
        ? `This is the number from ${brand}’s last check. Its data or access changed since, so ${brand} needs to check it again before saying anything about it.`
        : wholeSet && details?.last_known
          ? `These are the numbers from ${brand}’s last check. Their data or access changed since, so ${brand} needs to check them again before saying anything about them.`
          : `Its data or access changed after ${brand}’s last check, so that check no longer counts. Check again to see the number.`
      : wholeSet
        ? (setResult?.summary ?? `${brand} hasn’t run this check yet.`)
        : `${brand} hasn’t checked this number yet. It joins the next scheduled check.`)
  const panelExplanation =
    panelHeadline && panelExplanationRaw.replace(/\.$/, '') === panelHeadline.replace(/\.$/, '')
      ? null
      : panelExplanationRaw
  const checkedAt =
    opened?.finding || assessment || observation || (wholeSet && setResult)
      ? (setResult?.evaluated_at ?? details?.last_known?.evaluated_at ?? undefined)
      : undefined
  const setNeedsAttention = !!setResult?.assessments.some((row) => row.status === 'attention')
  const panelTone: { tone: StatusTone; label: string } = resolvedFinding
    ? { tone: 'ready', label: 'Resolved' }
    : openFinding || assessment?.status === 'attention' || (wholeSet && setNeedsAttention)
      ? { tone: 'needs-you', label: 'Needs attention' }
      : assessment?.status === 'okay' || (wholeSet && setResult)
        ? { tone: 'ready', label: 'Normal' }
        : assessment
          ? { tone: 'unavailable', label: 'Couldn’t judge' }
          : details?.outdated
            ? { tone: 'scheduled', label: 'Out of date' }
            : { tone: 'scheduled', label: 'Not checked yet' }
  const numberStatus: MetricStatus | undefined =
    panelTone.tone === 'needs-you'
      ? { label: 'Needs attention', tone: 'bad' }
      : panelTone.tone === 'ready' && !resolvedFinding && !wholeSet
        ? shownStatus
        : undefined
  const panelSubtitle =
    opened && opened.set.scope === 'shared'
      ? wholeSet
        ? 'Shared check'
        : `Shared check · ${opened.set.name}`
      : opened && !wholeSet && !opened.indicator?.source.home_pin_id
        ? opened.set.name
        : undefined
  const checking = ['queued', 'running'].includes(opened?.set.latest_evaluation?.status ?? '')
  const unchecked = !!opened && !assessment && !opened.finding && !(wholeSet && setResult)
  const behindData = !!checkedAt && !!details?.outdated
  const oldData =
    !!checkedAt &&
    !behindData &&
    (observation ? observation.status === 'stale' : !!details?.data_stale)
  const recheckInline =
    !!opened && opened.set.capabilities.evaluate && (unchecked || (behindData && !resolvedFinding))
  const setRows = wholeSet
    ? (opened.set.indicators ?? [])
        .map((indicator) => {
          const judged = setResult?.assessments.find((row) => row.indicator_id === indicator.id)
          const seenValue = (setResult ?? details?.last_known)?.observations.find(
            (row) => row.indicator_id === indicator.id,
          )
          return { indicator, judged, seenValue }
        })
        .sort(
          (a, b) =>
            Number(b.judged?.status === 'attention') - Number(a.judged?.status === 'attention'),
        )
    : []
  const shownRows = checkFilter
    ? setRows.filter((row) => matchesAllTerms(readable(row.indicator.name), checkFilter))
    : setRows
  const openRow = (indicator: Indicator) =>
    openEntry({ set: opened!.set, indicator }, readable(indicator.name))
  const attention = panelTone.tone === 'needs-you'
  const statusMark = numberStatus ? (
    <span className="metric-tile__state" data-tone={numberStatus.tone} data-flush="">
      <span className="metric-tile__state-dot" aria-hidden="true" />
      {numberStatus.label}
    </span>
  ) : (
    <StatusMark
      tone={panelTone.tone}
      label={panelTone.label === 'Normal' ? 'Within its usual range' : panelTone.label}
    />
  )
  const priorPoint =
    observation?.series && observation.series.length > 1
      ? observation.series[observation.series.length - 2]
      : undefined
  const previousPeriod =
    priorPoint && observation?.previous === priorPoint.value ? priorPoint.period : undefined
  const plan =
    typeof observation?.value === 'number'
      ? planOf(observation.value, observation.target ?? null, observation.unit ?? null)
      : null
  const longExplanation = !!panelExplanation && panelExplanation.length > 320
  const about = opened
    ? `monitoring set ${opened.set.id}${opened.indicator ? `, indicator ${opened.indicator.id}` : ''}`
    : ''
  const snapshotChanges = comparisons(observation)
  const ownPin = opened?.indicator?.source.home_pin_id
  const numberLinked = !!(observation && checkedAt && sourceHref(observation.source))
  const panelMenu: OverflowMenuItem[] = opened
    ? (
        [
          recheckInline
            ? null
            : {
                label: 'Check now',
                disabled:
                  mutation.isPending ||
                  !opened.set.capabilities.evaluate ||
                  ['queued', 'running'].includes(opened.set.latest_evaluation?.status ?? ''),
                disabledReason: !opened.set.capabilities.evaluate
                  ? 'Only the owner of this check can run it now.'
                  : ['queued', 'running'].includes(opened.set.latest_evaluation?.status ?? '')
                    ? 'A check is already running.'
                    : undefined,
                onSelect: () => mutation.mutate({ kind: 'evaluate', id: opened.set.id }),
              },
          opened.indicator && !numberLinked && sourceHref(opened.indicator.source)
            ? {
                label: sourceLinkLabel(opened.indicator.source),
                href: sourceHref(opened.indicator.source)!,
              }
            : null,
          !ownPin && shownPin
            ? {
                label: 'Unpin from Home',
                danger: true,
                separator: true,
                onSelect: () =>
                  setRemoving({
                    pinId: shownPin,
                    name: panelName,
                    followedIn: opened.set.name,
                  }),
              }
            : null,
          ownPin
            ? {
                label: 'Unpin and stop checking',
                danger: true,
                separator: true,
                onSelect: () =>
                  setRemoving({
                    pinId: ownPin,
                    name: panelName,
                  }),
              }
            : automaticSet && opened.followed !== false
              ? {
                  label: 'Unpin all numbers in this check',
                  danger: true,
                  separator: true,
                  onSelect: () => setRemoving({ setId: opened.set.id, name: opened.set.name }),
                }
              : opened.followed === false
                ? null
                : opened.set.following_set
                  ? {
                      label: 'Stop following this check',
                      separator: true,
                      onSelect: () =>
                        void mutation
                          .mutateAsync({ kind: 'follow', id: opened.set.id, selected: false })
                          .then(close, () => undefined),
                    }
                  : opened.indicator
                    ? {
                        label: 'Stop following this number',
                        separator: true,
                        onSelect: () =>
                          void mutation
                            .mutateAsync({
                              kind: 'follow',
                              id: opened.indicator!.id,
                              indicator: true,
                              selected: false,
                            })
                            .then(close, () => undefined),
                      }
                    : null,
        ] as (OverflowMenuItem | null)[]
      ).filter((item): item is OverflowMenuItem => item !== null)
    : []
  return (
    <MonitoringContext.Provider value={enabled && brief.data !== null ? surface : null}>
      {children}
      {enabled && (
        <ResourcePicker
          open={adding}
          title="Follow number sets"
          kinds={kinds}
          submitLabel={(count) => `Follow ${count}`}
          unavailable={alreadyFollowed}
          onSubmit={async (chosen) => {
            for (const item of chosen)
              await mutation.mutateAsync({ kind: 'follow', id: item.id, selected: true })
            setAdding(false)
          }}
          onDismiss={() => setAdding(false)}
          empty={
            sets.isPending
              ? 'Loading number sets…'
              : sets.isError
                ? 'Number sets couldn’t be loaded. Close this and try again.'
                : `No number sets are shared with you yet. Ask ${brand} to create one.`
          }
        />
      )}
      {enabled && detailOpen && (
        <SidePanel
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          title={panelName}
          subtitle={panelSubtitle}
          lead={<KindTile kind="metrics" size={28} />}
          leadEnd={
            opened ? <OverflowMenu label={`More for ${panelName}`} items={panelMenu} /> : undefined
          }
          closeLabel="Close"
        >
          {linked.isPending && (
            <StateView state="loading" message={`Loading what ${brand} found`} />
          )}
          {linked.isError && (
            <SectionFailed
              title="This check is no longer available. Your access to its sources may have changed."
              onRetry={() => void linked.refetch()}
            />
          )}
          {opened && (
            <div className="tw:flex tw:flex-col tw:gap-6 tw:pt-4">
              {observation && checkedAt && (
                <section aria-label="The number" className="tw:flex tw:flex-col tw:gap-2">
                  <h3 className="tw:sr-only">The number</h3>
                  <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1">
                    <span className="tw:text-3xl tw:font-semibold tw:tabular-nums">
                      {typeof observation.value === 'number'
                        ? formatValue(
                            observation.value,
                            observation.unit ?? null,
                            fineSeries(observation.series, observation.unit ?? null),
                          )
                        : 'Couldn’t read the value'}
                    </span>
                    {snapshotChanges.previous && (
                      <span className="tw:inline-flex tw:items-center tw:gap-1.5">
                        <DeltaChip {...snapshotChanges.previous} />
                        {snapshotChanges.previous.short && previousPeriod && (
                          <span aria-hidden="true" className="tw:text-sm tw:text-muted-foreground">
                            vs {periodLabel(previousPeriod)}
                          </span>
                        )}
                      </span>
                    )}
                    {plan && <span className="tw:text-sm tw:text-muted-foreground">{plan}</span>}
                  </span>
                  <span className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-x-4 tw:gap-y-1 tw:text-sm tw:text-muted-foreground">
                    <Facts
                      items={[
                        observation.period ? periodName(observation.period) : null,
                        observation.refreshed_at ? (
                          <>
                            Updated <Timestamp value={observation.refreshed_at} mode="relative" />
                          </>
                        ) : null,
                        verification(observation) === 'Verified' ? (
                          <StatusMark tone="ready" label="Approved definition" />
                        ) : verification(observation) === 'Verification lapsed' ? (
                          'Approval lapsed'
                        ) : (
                          'Definition not approved yet'
                        ),
                      ]}
                    />
                    {sourceHref(observation.source) && (
                      <AppLink href={sourceHref(observation.source)!}>
                        {sourceLinkLabel(observation.source)}
                      </AppLink>
                    )}
                  </span>
                  {observation.series && observation.series.length > 1 && (
                    <PanelChart
                      series={observation.series}
                      target={observation.target ?? null}
                      unit={observation.unit ?? null}
                      alert={assessment?.status === 'attention'}
                      label={panelName}
                    />
                  )}
                </section>
              )}
              <section
                aria-label={`What ${brand} found`}
                className="number-panel__finding tw:flex tw:flex-col tw:gap-3 tw:bg-muted tw:p-4"
              >
                <h3 className="tw:sr-only">What {brand} found</h3>
                <Facts
                  items={[
                    statusMark,
                    resolvedFinding?.resolved_at ? (
                      <Timestamp value={resolvedFinding.resolved_at} mode="relative" />
                    ) : checkedAt ? (
                      <>
                        Checked <Timestamp value={checkedAt} mode="relative" />
                        {oldData && ', on data older than usual'}
                      </>
                    ) : null,
                    details?.outdated && opened.set.next_due_at ? (
                      <>
                        Next check <Timestamp value={opened.set.next_due_at} mode="relative" />
                      </>
                    ) : null,
                  ]}
                />
                {panelHeadline && (
                  <p className={attention ? 'tw:m-0 tw:text-base tw:font-semibold' : 'tw:m-0'}>
                    {panelHeadline}
                  </p>
                )}
                {panelExplanation && (
                  <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
                    <div
                      className={
                        longExplanation && !expanded
                          ? 'number-panel__clamp tw:text-muted-foreground'
                          : 'tw:text-muted-foreground'
                      }
                    >
                      <ProseBlock source={panelExplanation} />
                    </div>
                    {longExplanation && (
                      <span className="number-panel__nudge">
                        <Button
                          variant="invisible"
                          size="small"
                          aria-expanded={expanded}
                          onClick={() => setExpanded((value) => !value)}
                        >
                          {expanded ? 'Show less' : 'Show more'}
                        </Button>
                      </span>
                    )}
                  </div>
                )}
                {resolvedFinding && (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                    {brand} no longer sees this as a concern.
                  </p>
                )}
                {findingSeen && (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{findingSeen}</p>
                )}
                {(!telling || !openFinding) && (
                  <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
                    {recheckInline && (
                      <Button
                        variant="secondary"
                        size="small"
                        disabled={mutation.isPending || checking}
                        disabledReason={checking ? 'A check is already running.' : undefined}
                        onClick={() => mutation.mutate({ kind: 'evaluate', id: opened.set.id })}
                      >
                        {checking
                          ? 'Checking…'
                          : unchecked && !details?.outdated
                            ? 'Check now'
                            : 'Check again'}
                      </Button>
                    )}
                    {onAsk && (
                      <Button
                        variant="secondary"
                        size="small"
                        onClick={() =>
                          void askInChat(
                            askQuestion(brand, panelName, opened.set.name, panelHeadline),
                            [],
                            undefined,
                            true,
                          )
                        }
                      >
                        {attention || openFinding ? `Ask ${brand} why` : `Ask ${brand} about it`}
                      </Button>
                    )}
                    {openFinding && onAsk && (
                      <Button
                        ref={tellButton}
                        variant="secondary"
                        size="small"
                        onClick={() => {
                          setExpanded(false)
                          setTelling(true)
                        }}
                      >
                        Tell someone
                      </Button>
                    )}
                    {openFinding && !findingSeen && (
                      <>
                        <Button
                          variant="invisible"
                          size="small"
                          title={`Only for you. ${brand} tells you again if it changes in a way that matters.`}
                          disabled={mutation.isPending}
                          onClick={() =>
                            mutation.mutate({
                              kind: 'acknowledge',
                              id: openFinding.id,
                              revision: openFinding.attention_revision,
                            })
                          }
                        >
                          Mark as seen
                        </Button>
                        <Button
                          variant="invisible"
                          size="small"
                          disabled={mutation.isPending}
                          onClick={() =>
                            mutation.mutate({
                              kind: 'snooze',
                              id: openFinding.id,
                              revision: openFinding.attention_revision,
                            })
                          }
                        >
                          Remind me tomorrow
                        </Button>
                      </>
                    )}
                    {opened.followed === false && (
                      <Button
                        variant="secondary"
                        size="small"
                        disabled={mutation.isPending}
                        onClick={() =>
                          mutation.mutate({ kind: 'follow', id: opened.set.id, selected: true })
                        }
                      >
                        Follow
                      </Button>
                    )}
                  </span>
                )}
                {telling && openFinding && onAsk && (
                  <div className="tw:flex tw:flex-col tw:gap-3 tw:border-t tw:border-border tw:pt-3">
                    {ownerArtifact && owner.isPending ? (
                      <StateView state="loading" message="Finding who owns this number" />
                    ) : (
                      <TellSomeone
                        key={openFinding.id}
                        brand={brand}
                        name={panelName}
                        headline={panelHeadline ?? undefined}
                        about={about}
                        to={owner.data ?? ''}
                        onCancel={() => {
                          setTelling(false)
                          requestAnimationFrame(() => tellButton.current?.focus())
                        }}
                      />
                    )}
                  </div>
                )}
              </section>
              {wholeSet && setRows.length > 0 && (
                <SidePanelSection title="Numbers in this check">
                  {setRows.length > QUICK_FILTER_THRESHOLD && (
                    <DebouncedSearchInput
                      q={checkFilter}
                      label="Find a number in this check"
                      placeholder="Find a number"
                      onCommit={setCheckFilter}
                    />
                  )}
                  {shownRows.length === 0 && (
                    <StateView
                      state="nothing_found"
                      message={`No number in this check matches “${checkFilter}”.`}
                      action={
                        <Button variant="secondary" size="small" onClick={() => setCheckFilter('')}>
                          Clear search
                        </Button>
                      }
                    />
                  )}
                  <LandingList
                    label="Numbers in this check"
                    items={shownRows}
                    itemKey={(row) => row.indicator.id}
                    search={{
                      elsewhere: 'Find a number above the list filters every number in the check.',
                    }}
                  >
                    {({ indicator, judged, seenValue }) => (
                      <ListRow
                        key={indicator.id}
                        title={readable(indicator.name)}
                        sub={
                          typeof seenValue?.value === 'number'
                            ? formatValue(seenValue.value, seenValue.unit ?? null)
                            : undefined
                        }
                        trailing={
                          judged?.status === 'attention' ? (
                            <span className="metric-tile__state" data-tone="bad" data-flush="">
                              <span className="metric-tile__state-dot" aria-hidden="true" />
                              Needs attention
                            </span>
                          ) : (
                            <StatusMark
                              tone={
                                judged?.status === 'okay'
                                  ? 'ready'
                                  : judged
                                    ? 'unavailable'
                                    : 'scheduled'
                              }
                              label={
                                judged?.status === 'okay'
                                  ? 'Within its usual range'
                                  : judged
                                    ? 'Couldn’t judge'
                                    : details?.outdated
                                      ? 'Out of date'
                                      : 'Not checked yet'
                              }
                            />
                          )
                        }
                        onClick={() => openRow(indicator)}
                      />
                    )}
                  </LandingList>
                </SidePanelSection>
              )}
              {evidence.some(
                (item) =>
                  readable(
                    item.title ??
                      item.source?.metric_id ??
                      item.source?.key ??
                      item.source?.query_name ??
                      item.id,
                  ).toLowerCase() !== panelName.toLowerCase(),
              ) && (
                <SidePanelSection title="Sources">
                  <LandingList
                    label="Sources"
                    items={evidence}
                    itemKey={(item) => item.id}
                    search={{
                      text: (item) =>
                        readable(
                          item.title ??
                            item.source?.metric_id ??
                            item.source?.key ??
                            item.source?.query_name ??
                            item.id,
                        ),
                      noun: { one: 'source', other: 'sources' },
                    }}
                  >
                    {(item) => (
                      <ListRow
                        key={item.id}
                        title={readable(
                          item.title ??
                            item.source?.metric_id ??
                            item.source?.key ??
                            item.source?.query_name ??
                            item.id,
                        )}
                        href={item.source ? sourceHref(item.source) : undefined}
                        interactive={!!item.source && !!sourceHref(item.source)}
                      />
                    )}
                  </LandingList>
                </SidePanelSection>
              )}
            </div>
          )}
        </SidePanel>
      )}
      <ConfirmAction
        open={!!removing}
        title={
          removing?.pinId
            ? `Unpin “${removing.name}”?`
            : `Unpin the numbers in “${removing?.name ?? ''}”?`
        }
        body={
          removing?.pinId
            ? removing.followedIn
              ? `This removes the pin and its own automatic check. You still follow “${removing.followedIn}”, so the number stays on Home until you stop following it.`
              : removing.unsure
                ? 'This removes the number from Home and stops any automatic tracking of it.'
                : 'This removes the number from Home and stops its automatic tracking.'
            : 'This removes every number in this set from Home and stops their automatic tracking.'
        }
        confirmLabel={removing?.pinId ? 'Unpin' : 'Unpin all numbers'}
        busy={removePins.isPending}
        error={
          removePins.isError ? 'Could not unpin. Refresh your indicators and try again.' : undefined
        }
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) removePins.mutate(removing)
        }}
      />
    </MonitoringContext.Provider>
  )
}
