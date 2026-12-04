import { Button, ButtonInline } from '@keboola/design'
import { ChartLine, Pencil, Plus, RotateCw, SearchIcon } from '@keboola/design/icons'
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { Fragment, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { apiErrorCode } from '../../api/errorMessages'
import { AppLink, StateView, matchesAllTerms } from '../../patterns'
import { LandingArrange } from '../../patterns/LandingArrange'
import { LandingSection } from '../../patterns/LandingPage'
import {
  MetricTile,
  MetricTileAdd,
  MetricTileGrid,
  MetricTileNotice,
  MetricTileSuggested,
} from '../../patterns/MetricTile'
import { SectionEmpty, SectionFailed } from '../../patterns/SectionEmpty'
import { DebouncedSearchInput } from '../../patterns/DebouncedSearchInput'
import { IconButton } from '../../patterns/IconButton'
import { toast } from '../../patterns/toast'
import {
  CANDIDATES_KEY,
  PINS_KEY,
  type AgentResult,
  type HomePin,
  type HomePinList,
  type TileCandidate,
  type TileCandidateList,
  type TileData,
  type homeDashboardApi,
} from './api'
import { MONITORING_KEY, useMonitoringHome } from './MonitoringHome'
import { ReportNumberPanel } from './ReportNumberPanel'
import { APP_UNAVAILABLE, appHref, appTileKey, appWhyQuestion, staleLabel } from './appTiles'
import { METRIC_UNAVAILABLE, metricHref, metricWhyQuestion } from './metricTiles'
import { USAGE_UNAVAILABLE, pinSource } from './usageTiles'
import { credentialFailure, useCandidateFix } from './candidateFix'
import { askInChat } from './HomeAsk'
import { SuggestedNumbers } from './SuggestedNumbers'
import { tileQuery } from './livePins'
import { NUMBERS_ID, suggestedNumbers } from './model'
import { lastShape, rememberShape, useSettledHeight } from './lastShape'
import { keepAcronyms } from '../../patterns/titleText'
import {
  calm,
  reviewHref,
  tileBlocked,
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
import { AddTileDialog } from './AddTileDialog'
import { FAILED_TITLE, shortTitle, tileFailure, valueFailure } from './tileFailure'

const REPORT_TRACK = { item: HOME_ITEM_NUMBER, kind: 'agent' }

type Client = ReturnType<typeof homeDashboardApi>

const reportTag = (agent?: string) => (agent ? `From ${keepAcronyms(agent)}` : 'From a report')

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

const dataModeOf = (value: TileData): TileCandidate['data_mode'] | undefined =>
  value.mode === 'shared' || value.mode === 'viewer' ? value.mode : undefined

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
    const reason = tileFailure(data.error)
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

const pickHint = (usage: boolean, metrics: boolean) => {
  if (metrics) return 'Pin one of your metrics'
  return usage
    ? 'Pin a usage number or one from an artifact'
    : 'Pin one from an artifact with live data'
}

export function addTileHint(usage: boolean, metrics = false): string {
  return pickHint(usage, metrics)
}

const ROW = 4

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
    enabled: addTile || filled === 0,
    select: (list: TileCandidateList) => ({
      usage: (list.usage ?? []).length > 0,
      metrics: (list.metrics ?? []).length > 0 || (list.apps ?? []).length > 0,
    }),
  })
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
