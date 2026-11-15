import { Button, ButtonInline } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ApiError, unwrap } from '../../api/errors'
import {
  AppLink,
  ConfirmAction,
  ListRow,
  ResourcePicker,
  StateView,
  StatusMark,
  Timestamp,
  matchesAllTerms,
} from '../../patterns'
import { DeltaChip } from '../../patterns/DeltaChip'
import { LandingList } from '../../patterns/LandingPage'
import { MetricTile } from '../../patterns/MetricTile'
import { ProseBlock } from '../../patterns/ProseView'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { toast } from '../../patterns/toast'
import { changeOf, formatValue, tileLabel } from './tileView'
import { metricHref } from './metricTiles'
import { PINS_KEY, type HomePin } from './api'

type Source = components['schemas']['MonitoringSourceOut']
type Observation = components['schemas']['MonitoringObservationOut']
type Indicator = components['schemas']['MonitoringIndicatorOut']
type SetRow = components['schemas']['MonitoringSetOut']
type Finding = components['schemas']['MonitoringFindingOut']
type Evaluation = components['schemas']['MonitoringEvaluationOut']
type Entry = { set: SetRow; indicator: Indicator }
type PinRemoval = { name: string; pinId?: string; setId?: string }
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
  return source.kind === 'artifact'
    ? `/artifacts/${encodeURIComponent(source.artifact_id ?? '')}`
    : metricHref(source.metric_id ?? '')
}

export function monitoringSourceKey(source: Source): string {
  return JSON.stringify(
    source.kind === 'metric'
      ? ['metric', source.metric_id]
      : source.kind === 'usage'
        ? ['usage', source.key]
        : ['artifact', source.artifact_id, source.query_name],
  )
}

function pinSource(pin: HomePin): Source {
  if (pin.kind === 'usage') return { kind: 'usage', key: pin.query_name }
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
  return entry.set.evaluation?.result?.observations.find(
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
      good: null,
      unit: observation.unit ?? null,
      series: !!observation.series?.length,
    })
  return { target: compare(true), previous: compare(false) }
}

interface MonitoringSurface {
  matches: (pin: HomePin) => boolean
  matchesSearch: (pin: HomePin) => boolean
  decoration: (pin: HomePin, unpin: () => void) => ReactNode
  extras: (pins: HomePin[]) => Array<{ key: string; label: string; node: ReactNode }>
  controls: ReactNode
  followSets: () => void
  status: ReactNode
  search: string
  onSearch: (search: string) => void
  settled: boolean
}
const MonitoringContext = createContext<MonitoringSurface | null>(null)
export const useMonitoringHome = () => useContext(MonitoringContext)

type MonitoringQuery = { numbers?: string; cursor?: string; finding?: string; set?: string }

export function MonitoringHome({
  api,
  enabled,
  onAsk,
  query,
  onQuery,
  children,
}: {
  api: ApiClient
  enabled: boolean
  onAsk?: (text: string) => void
  query: MonitoringQuery
  onQuery: (patch: MonitoringQuery) => void
  children: ReactNode
}) {
  const cache = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<PinRemoval | null>(null)
  const [selected, setSelected] = useState<{
    setId: string
    indicatorId: string
    displayName?: string
  } | null>(null)
  const cursor = query.cursor
  const localSelection = query.finding || query.set ? null : selected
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
  const sets = useQuery({
    queryKey: [...MONITORING_KEY, 'available'],
    enabled: enabled && adding,
    queryFn: async () =>
      unwrap(api.GET('/api/v1/monitoring/sets', { params: { query: { limit: 100 } } })),
  })
  const mutation = useMutation({
    mutationFn: async (action: {
      kind: 'follow' | 'evaluate' | 'acknowledge' | 'snooze'
      id: string
      revision?: number
      selected?: boolean
      indicator?: boolean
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
    onSuccess: () => {
      void cache.invalidateQueries({ queryKey: MONITORING_KEY })
      void cache.invalidateQueries({ queryKey: PINS_KEY })
      toast('Monitoring updated')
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
    onSuccess: () => {
      void cache.invalidateQueries({ queryKey: MONITORING_KEY })
      void cache.invalidateQueries({ queryKey: PINS_KEY })
      setRemoving(null)
      close()
      toast('Unpinned numbers and stopped their automatic tracking')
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
  const kinds = useMemo(
    () => [
      {
        key: 'set',
        label: 'Indicator sets',
        glyph: 'metric' as const,
        items: (sets.data?.data ?? []).map((row) => ({
          id: row.id,
          kind: 'set',
          name: row.name,
          meta: row.scope,
        })),
        search: async (term: string, offset = 0) => {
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
            items: result.data.map((row) => ({
              id: row.id,
              kind: 'set',
              name: row.name,
              meta: row.scope,
            })),
            total: result.total,
            nextOffset: result.has_more ? offset + result.data.length : null,
          }
        },
      },
    ],
    [api, sets.data],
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
  const openEntry = (entry: Entry, displayName?: string) => {
    const finding = brief.data?.findings.find((row) => row.indicator_id === entry.indicator.id)
    onQuery({ finding: finding?.id, set: undefined })
    setSelected(
      finding ? null : { setId: entry.set.id, indicatorId: entry.indicator.id, displayName },
    )
  }
  const assessmentNote = (entry: Entry, snapshot: boolean, displayName?: string) => {
    const observation = observationFor(entry)
    const assessment = assessmentFor(entry)
    const evaluation = entry.set.evaluation
    const latest = entry.set.latest_evaluation
    const { target, previous } = comparisons(observation)
    const alias =
      displayName &&
      displayName !== entry.indicator.name &&
      query.numbers &&
      matchesAllTerms(entry.indicator.name, query.numbers)
        ? `${entry.indicator.name} · `
        : ''
    return (
      <ListRow
        key={entry.indicator.id}
        title={`${alias}${entry.set.name} · ${entry.set.scope === 'shared' ? 'Shared assessment' : 'Personal assessment'}`}
        sub={
          <>
            {snapshot && typeof observation?.value === 'number' && (
              <>
                Monitoring snapshot: {formatValue(observation.value, observation.unit ?? null)} ·{' '}
                {verification(observation)} · {observation.period && <>{observation.period} · </>}
                {target && <DeltaChip {...target} />}
                {previous && <DeltaChip {...previous} />}
              </>
            )}
            {evaluation?.result?.evaluated_at && (
              <>
                <Timestamp value={evaluation.result.evaluated_at} mode="relative" /> ·{' '}
              </>
            )}
            {entry.set.enabled === false
              ? 'Monitoring paused'
              : observation?.status === 'stale' || evaluation?.data_stale
                ? 'Historical assessment; source data is stale'
                : evaluation?.outdated
                  ? 'Assessment is outdated; evaluate again'
                  : observation?.status === 'unavailable'
                    ? 'Monitoring value unavailable; open the source or try evaluating again'
                    : (assessment?.headline ?? 'Waiting for the first monitoring assessment')}
            {latest?.status === 'failed' &&
              (evaluation?.result
                ? ' · Latest evaluation failed; previous assessment retained'
                : ' · Latest evaluation failed; no assessment available yet')}
            {latest?.status === 'queued' && ' · Evaluation queued'}
            {latest?.status === 'running' && ' · Evaluation running'}
          </>
        }
        onClick={() => openEntry(entry, alias ? entry.indicator.name : displayName)}
      />
    )
  }
  const surface: MonitoringSurface = {
    matches: () => true,
    matchesSearch: (pin) => !!query.numbers?.trim() && forPin(pin).length > 0,
    decoration: (pin, unpin) => {
      const entries = forPin(pin)
      return (
        <>
          {entries.length ? (
            entries.map((entry) =>
              assessmentNote(entry, true, tileLabel(pin.query_name, pin.query_description)),
            )
          ) : query.numbers ? (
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
          ) : (
            <StatusMark tone="running" label="Monitoring setup pending" />
          )}
          <ButtonInline color="link" onClick={unpin}>
            Unpin and stop tracking this pin
          </ButtonInline>
        </>
      )
    },
    extras: (pins) => {
      const pinned = new Set(
        pins.flatMap((pin) => {
          const source = pinSource(pin)
          return source ? [monitoringSourceKey(source)] : []
        }),
      )
      return [...groups.entries()]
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
        .map(([key, entries]) => {
          const entry = entries.reduce((latest, candidate) => {
            const candidateHasNumber = hasNumericObservation(candidate)
            const latestHasNumber = hasNumericObservation(latest)
            if (candidateHasNumber !== latestHasNumber)
              return candidateHasNumber ? candidate : latest
            return observationTime(candidate) > observationTime(latest) ? candidate : latest
          })
          const observation = observationFor(entry)
          const { target, previous } = comparisons(observation)
          return {
            key: `monitoring:${key}`,
            label: entry.indicator.name,
            node: (
              <MetricTile
                label={entry.indicator.name}
                href={sourceHref(entry.indicator.source)}
                source={`Monitoring snapshot · ${verification(observation)}`}
                updated={observation?.refreshed_at}
                stale={observation?.status === 'stale' || entry.set.evaluation?.outdated}
                state={
                  typeof observation?.value === 'number'
                    ? {
                        kind: 'ready',
                        value: formatValue(observation.value, observation.unit ?? null),
                        change: target ?? previous,
                        spark: observation.series?.map((point) => point.value),
                      }
                    : {
                        kind: 'unavailable',
                        title: entry.set.evaluation?.outdated
                          ? 'Assessment is outdated'
                          : 'No monitoring snapshot yet',
                        message: 'Open the assessment to evaluate this indicator set.',
                        action: (
                          <ButtonInline color="link" onClick={() => openEntry(entry)}>
                            Open assessment
                          </ButtonInline>
                        ),
                      }
                }
                after={
                  <>
                    {target && previous && <DeltaChip {...previous} />}
                    {observation?.period && (
                      <StateView state="empty" message={observation.period} />
                    )}
                    {entries.map((item) => assessmentNote(item, false))}
                  </>
                }
              />
            ),
          }
        })
    },
    followSets: () => setAdding(true),
    controls: (
      <ButtonInline color="link" onClick={() => setAdding(true)}>
        Follow indicator sets
      </ButtonInline>
    ),
    status: (
      <>
        {brief.isPending && <StateView state="loading" message="Loading monitoring assessments" />}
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
    settled: brief.isSuccess,
  }
  const automaticSet =
    !!opened?.set.indicators?.length &&
    opened.set.indicators.every((row) => !!row.source.home_pin_id)
  const details = opened?.evaluation ?? opened?.set.evaluation
  const observation = details?.result?.observations.find(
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
    onQuery({ finding: undefined, set: undefined })
  }
  return (
    <MonitoringContext.Provider value={enabled && brief.data !== null ? surface : null}>
      {children}
      {enabled && (
        <ResourcePicker
          open={adding}
          title="Follow indicator sets"
          kinds={kinds}
          submitLabel={(count) => `Follow ${count}`}
          onSubmit={async (chosen) => {
            for (const item of chosen)
              await mutation.mutateAsync({ kind: 'follow', id: item.id, selected: true })
            setAdding(false)
          }}
          onDismiss={() => setAdding(false)}
          empty="No accessible indicator sets yet. Ask Agnes to create one."
        />
      )}
      {enabled && detailOpen && (
        <SidePanel
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          title={opened?.finding?.headline ?? opened?.indicator?.name ?? 'Monitoring assessment'}
          subtitle={opened?.set.name}
        >
          {detailOpen && linked.isPending && (
            <StateView state="loading" message="Loading assessment" />
          )}
          {detailOpen && linked.isError && (
            <SectionFailed
              title="This assessment is unavailable. Your source access may have changed."
              onRetry={() => void linked.refetch()}
            />
          )}
          {opened && (
            <>
              <SidePanelSection title="Assessment">
                <ProseBlock
                  source={
                    opened.finding?.explanation ??
                    assessment?.explanation ??
                    details?.result?.summary ??
                    'This indicator has not been assessed yet.'
                  }
                />
                {details?.result?.evaluated_at && (
                  <Timestamp value={details.result.evaluated_at} mode="relative" />
                )}
                {(details?.data_stale || details?.outdated) && (
                  <StateView
                    state="empty"
                    message="This is a historical assessment. Evaluate again for a current assessment."
                  />
                )}
                <Button
                  variant="secondary"
                  size="small"
                  disabled={
                    mutation.isPending ||
                    !opened.set.capabilities.evaluate ||
                    ['queued', 'running'].includes(opened.set.latest_evaluation?.status ?? '')
                  }
                  disabledReason={
                    !opened.set.capabilities.evaluate
                      ? 'Only the set owner can request an evaluation.'
                      : ['queued', 'running'].includes(opened.set.latest_evaluation?.status ?? '')
                        ? 'An evaluation is already queued or running.'
                        : undefined
                  }
                  onClick={() => mutation.mutate({ kind: 'evaluate', id: opened.set.id })}
                >
                  Evaluate now
                </Button>
              </SidePanelSection>
              {evidence.length > 0 && (
                <SidePanelSection title="Based on">
                  <LandingList label="Assessment evidence">
                    {evidence.map((item) => (
                      <ListRow
                        key={item.id}
                        title={
                          item.title ??
                          item.source?.metric_id ??
                          item.source?.key ??
                          item.source?.query_name ??
                          item.id
                        }
                        sub={item.kind}
                        href={item.source ? sourceHref(item.source) : undefined}
                        interactive={!!item.source && !!sourceHref(item.source)}
                      />
                    ))}
                  </LandingList>
                </SidePanelSection>
              )}
              {observation && (
                <SidePanelSection title="Monitoring snapshot">
                  <StateView
                    state="empty"
                    message={
                      typeof observation.value === 'number'
                        ? formatValue(observation.value, observation.unit ?? null)
                        : 'Source value unavailable'
                    }
                  />
                  {sourceHref(observation.source) && (
                    <AppLink href={sourceHref(observation.source)!}>
                      {observation.source.kind === 'metric' ? 'Open metric' : 'Open artifact'}
                    </AppLink>
                  )}
                  <StatusMark
                    tone={verification(observation) === 'Verified' ? 'ready' : 'unavailable'}
                    label={verification(observation)}
                  />
                  {observation.refreshed_at && (
                    <Timestamp value={observation.refreshed_at} mode="relative" />
                  )}
                </SidePanelSection>
              )}
              {opened.finding && (
                <SidePanelSection title="Situation">
                  <StateView
                    state="empty"
                    message="Acknowledging does not resolve the situation. A materially changed revision can appear during a snooze."
                  />
                  <Button
                    variant="secondary"
                    disabled={mutation.isPending}
                    onClick={() =>
                      mutation.mutate({
                        kind: 'acknowledge',
                        id: opened.finding!.id,
                        revision: opened.finding!.attention_revision,
                      })
                    }
                  >
                    Acknowledge
                  </Button>
                  <Button
                    variant="secondary"
                    disabled={mutation.isPending}
                    onClick={() =>
                      mutation.mutate({
                        kind: 'snooze',
                        id: opened.finding!.id,
                        revision: opened.finding!.attention_revision,
                      })
                    }
                  >
                    Snooze 1 day
                  </Button>
                </SidePanelSection>
              )}
              <SidePanelSection title="Following">
                <StateView
                  state="empty"
                  message={
                    opened.indicator?.source.home_pin_id || automaticSet
                      ? 'Home pins are monitored automatically. Removing this tracking also unpins the corresponding numbers.'
                      : opened.followed === false
                        ? 'You are not currently following this set.'
                        : opened.set.following_set
                          ? 'You follow this whole indicator set.'
                          : 'You follow individual indicators.'
                  }
                />
                <ButtonInline
                  color="link"
                  disabled={mutation.isPending}
                  onClick={async () => {
                    if (opened.indicator?.source.home_pin_id) {
                      setRemoving({
                        pinId: opened.indicator.source.home_pin_id,
                        name: opened.indicator.name,
                      })
                      return
                    }
                    if (automaticSet && opened.followed !== false) {
                      setRemoving({ setId: opened.set.id, name: opened.set.name })
                      return
                    }
                    if (opened.followed === false)
                      await mutation.mutateAsync({
                        kind: 'follow',
                        id: opened.set.id,
                        selected: true,
                      })
                    else if (opened.set.following_set)
                      await mutation.mutateAsync({
                        kind: 'follow',
                        id: opened.set.id,
                        selected: false,
                      })
                    else if (opened.indicator)
                      await mutation.mutateAsync({
                        kind: 'follow',
                        id: opened.indicator.id,
                        indicator: true,
                        selected: false,
                      })
                    close()
                  }}
                >
                  {opened.indicator?.source.home_pin_id
                    ? 'Unpin and stop tracking this pin'
                    : automaticSet
                      ? 'Unpin this set’s numbers'
                      : opened.followed === false
                        ? 'Follow this set'
                        : opened.set.following_set
                          ? 'Stop following this set'
                          : 'Stop following this indicator'}
                </ButtonInline>
                {onAsk && (
                  <ButtonInline
                    color="link"
                    onClick={() =>
                      onAsk(
                        `Explain or configure monitoring for indicator set ${opened.set.id}${opened.indicator ? ` and indicator ${opened.indicator.id}` : ''}. Use stored evidence and distinguish verified numbers from agent judgment.`,
                      )
                    }
                  >
                    Ask in chat
                  </ButtonInline>
                )}
              </SidePanelSection>
            </>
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
            ? 'This removes the number from Home and stops its automatic tracking.'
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
