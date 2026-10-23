import { Button, ButtonInline, Skeleton } from '@keboola/design'
import { ChartLine, Check, Plus, Sparkles } from '@keboola/design/icons'
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import {
  AppLink,
  DialogShell,
  ListRow,
  StateView,
  matchesAllTerms,
  type OverflowMenuItem,
} from '../../patterns'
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
import { toast } from '../../patterns/toast'
import {
  PINS_KEY,
  type AgentResult,
  type HomePin,
  type HomePinList,
  type TileCandidate,
  type TileData,
  type homeDashboardApi,
} from './api'
import { askInChat } from './HomeAsk'
import { tileQuery } from './livePins'
import { NUMBERS_ID, suggestedNumbers } from './model'
import {
  reviewHref,
  tileBlocked,
  humanFailure,
  tileLabel,
  tileView,
  waitingTitle,
  waitsForApproval,
} from './tileView'

type Client = ReturnType<typeof homeDashboardApi>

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

function failure(error: unknown): { message: string; detail?: string } {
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
    }),
    detail: text || undefined,
  }
}

const whyQuestion = (label: string, pin: HomePin) =>
  `Why is “${label}” at its current value? It comes from the “${pin.artifact_title ?? 'pinned'}” artifact (query ${pin.query_name}).`

function ReviewLink({ href, isAdmin }: { href: string; isAdmin: boolean }) {
  if (!isAdmin) return null
  return (
    <AppLink href={href} className="landing-card__link">
      Review and approve
    </AppLink>
  )
}

function TileActions({ source, onRetry }: { source: string; onRetry?: () => void }) {
  return (
    <>
      {onRetry && (
        <Button variant="secondary" size="small" onClick={onRetry}>
          Retry
        </Button>
      )}
      <AppLink href={source} className="landing-card__link">
        Open artifact
      </AppLink>
    </>
  )
}

function PinnedTile({
  pin,
  data,
  isAdmin,
  onRemove,
}: {
  pin: HomePin
  data: TileQuery
  isAdmin: boolean
  onRemove: (pin: HomePin) => void
}) {
  const label = tileLabel(pin.query_name, pin.query_description)
  const source = `/artifacts/${encodeURIComponent(pin.artifact_id)}`
  const retry = () => void data.refetch()
  const menu: OverflowMenuItem[] = [
    ...(pin.available ? [{ label: 'Open', href: source }] : []),
    ...(pin.available
      ? [{ label: 'Ask why', onSelect: () => askInChat(whyQuestion(label, pin)) }]
      : []),
    { label: 'Remove from Home', onSelect: () => onRemove(pin), danger: true, separator: true },
  ]
  if (!pin.available) {
    const why = UNAVAILABLE[pin.unavailable_reason ?? ''] ?? UNAVAILABLE.removed!
    return (
      <MetricTile
        label={label}
        menu={menu}
        state={{
          kind: 'unavailable',
          title: why.title,
          message: why.message,
          action: (
            <Button variant="secondary" size="small" onClick={() => onRemove(pin)}>
              Remove
            </Button>
          ),
        }}
      />
    )
  }
  if (data.isPending) return <MetricTile label={label} menu={menu} state={{ kind: 'loading' }} />
  const value = data.data
  const artifact = { label: value?.title ?? pin.artifact_title ?? 'Artifact', href: source }
  if (!value) {
    const code = apiErrorCode(data.error)
    const blocked = tileBlocked(code)
    const known = blocked.title !== tileBlocked(undefined).title
    if (known)
      return (
        <MetricTile
          label={label}
          menu={menu}
          source={artifact}
          state={{
            kind: 'unavailable',
            title: blocked.title,
            message: blocked.message,
            action: waitsForApproval(code) ? (
              <ReviewLink href={source} isAdmin={isAdmin} />
            ) : (
              <TileActions source={source} />
            ),
          }}
        />
      )
    const reason = failure(data.error)
    return (
      <MetricTile
        label={label}
        menu={menu}
        source={artifact}
        state={{
          kind: 'unavailable',
          title: blocked.title,
          message: reason.message,
          detail: reason.detail,
          action: <TileActions source={source} onRetry={retry} />,
        }}
      />
    )
  }
  const view = tileView(value)
  if (view.state.kind === 'unavailable')
    return (
      <MetricTile
        label={label}
        menu={menu}
        source={artifact}
        updated={value.refreshed_at}
        state={{ ...view.state, action: <TileActions source={source} onRetry={retry} /> }}
      />
    )
  const moved =
    view.state.kind === 'ready' &&
    (view.state.change?.movement === 'up' || view.state.change?.movement === 'down')
  return (
    <MetricTile
      label={label}
      menu={menu}
      onAsk={moved ? () => askInChat(whyQuestion(label, pin)) : undefined}
      state={view.state}
      stale={view.stale || data.isError}
      updated={value.refreshed_at}
      source={artifact}
      problem={
        data.isError
          ? {
              text: 'Couldn’t refresh',
              action: (
                <ButtonInline color="link" onClick={retry}>
                  Retry
                </ButtonInline>
              ),
            }
          : undefined
      }
    />
  )
}

function useSeen<T extends Element>() {
  const ref = useRef<T | null>(null)
  const [seen, setSeen] = useState(typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    const el = ref.current
    if (seen || !el) return
    const watch = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setSeen(true)
    })
    watch.observe(el)
    return () => watch.disconnect()
  }, [seen])
  return { ref, seen }
}

function CandidateValue({ client, candidate }: { client: Client; candidate: TileCandidate }) {
  const { ref, seen } = useSeen<HTMLSpanElement>()
  const data = useQuery({
    queryKey: ['home-dashboard', 'tile', candidate.artifact_id, candidate.query_name],
    queryFn: () => client.tileData(candidate.artifact_id, candidate.query_name),
    enabled: seen,
    staleTime: 60_000,
    retry: false,
  })
  const view = data.data ? tileView(data.data) : null
  const state = view?.state
  return (
    <span ref={ref} className="metric-candidate__value">
      {!data.data && !data.isError ? (
        <Skeleton className="metric-candidate__skeleton" />
      ) : state?.kind === 'ready' ? (
        <>
          <span className="metric-candidate__figure">{state.value}</span>
          {state.change?.short && (
            <span className="metric-candidate__change" data-tone={state.change.tone}>
              {state.change.short}
            </span>
          )}
        </>
      ) : (
        <span className="metric-candidate__none">
          {waitsForApproval(apiErrorCode(data.error))
            ? 'Waiting for approval'
            : state?.kind === 'unavailable' && state.title === tileBlocked(undefined).title
              ? 'Couldn’t load'
              : 'No value yet'}
        </span>
      )}
    </span>
  )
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
  const [term, setTerm] = useState('')
  const [handing, setHanding] = useState<string | null>(null)
  const candidates = useQuery({
    queryKey: CANDIDATES_KEY,
    queryFn: client.candidates,
    enabled: open,
  })
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins, enabled: open })
  const pin = useMutation({
    mutationFn: (c: TileCandidate) => client.pin(c.artifact_id, c.query_name),
    onSuccess: (_, c) => {
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      void queryClient.invalidateQueries({ queryKey: CANDIDATES_KEY })
      toast.success(`Pinned “${tileLabel(c.query_name, c.description)}” to Home`)
      onClose()
    },
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const unpin = useMutation({
    mutationFn: (id: string) => client.unpin(id),
    onSuccess: (_, id) => {
      const gone = pins.data?.pins.find((p) => p.id === id)
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      void queryClient.invalidateQueries({ queryKey: CANDIDATES_KEY })
      if (gone) toast(`Removed “${tileLabel(gone.query_name, gone.query_description)}” from Home`)
    },
    onError: () => toast.error('Could not remove this number. Try again.'),
  })
  const pinIdOf = (c: TileCandidate) =>
    pins.data?.pins.find((p) => p.artifact_id === c.artifact_id && p.query_name === c.query_name)
      ?.id
  const busy = (c: TileCandidate) =>
    (pin.isPending &&
      pin.variables?.artifact_id === c.artifact_id &&
      pin.variables.query_name === c.query_name) ||
    (unpin.isPending && unpin.variables === pinIdOf(c))
  const shown = useMemo(
    () =>
      (candidates.data ?? [])
        .filter((c) =>
          matchesAllTerms([c.artifact_title ?? '', c.query_name, c.description ?? ''], term),
        )
        .sort((a, b) => Number(a.pinned) - Number(b.pinned)),
    [candidates.data, term],
  )
  const subject = term.trim()
  const track =
    onTrack && !full ? (
      <ListRow
        mark={
          <span className="metric-candidate__ask" aria-hidden="true">
            <Sparkles size={16} />
          </span>
        }
        title={subject ? `Ask ${brand} to track “${subject}”…` : `Ask ${brand} to track a number…`}
        sub="Describe it and it gets built with live data you can pin here"
        onClick={() => {
          setHanding(subject ? `Track ${subject} for me` : 'Track  for me')
          onClose()
        }}
      />
    ) : null
  return (
    <DialogShell
      open={open}
      title="Add a number to Home"
      size="large"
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
        full
          ? 'Home holds 8 numbers. Remove one to add another.'
          : 'Numbers come from artifacts with live data. Each person sees them with their own access.'
      }
      actions={
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <DebouncedSearchInput
          q={term}
          label="Search numbers and artifacts"
          placeholder="Search numbers and artifacts"
          onCommit={setTerm}
        />
        {candidates.isPending ? (
          <StateView state="loading" message="Finding numbers you can pin…" />
        ) : candidates.isError ? (
          <StateView state="failed" message="Numbers you can pin could not be loaded." />
        ) : candidates.data.length === 0 ? (
          <>
            <StateView
              state="empty"
              message="No artifact you can open has live data yet. Numbers you can pin show up here."
            />
            {track}
          </>
        ) : shown.length === 0 ? (
          <>
            <StateView state="nothing_found" message="Nothing matches your search." />
            {track}
          </>
        ) : (
          <div className="metric-candidates">
            {shown.map((c) => {
              const label = tileLabel(c.query_name, c.description)
              const pinId = c.pinned ? pinIdOf(c) : undefined
              return (
                <ListRow
                  key={`${c.artifact_id}:${c.query_name}`}
                  interactive={false}
                  title={label}
                  sub={
                    <>
                      {c.pinned && (
                        <span className="metric-candidate__on">
                          <Check size={12} aria-hidden />
                          On Home
                        </span>
                      )}
                      {[c.artifact_title ?? 'Artifact', c.description !== label && c.description]
                        .filter(Boolean)
                        .join(' · ')}
                    </>
                  }
                  trailing={<CandidateValue client={client} candidate={c} />}
                  action={
                    c.pinned ? (
                      <Button
                        variant="invisible"
                        size="small"
                        aria-label={`Remove ${label} from Home`}
                        disabled={!pinId || busy(c)}
                        onClick={() => pinId && unpin.mutate(pinId)}
                      >
                        Unpin
                      </Button>
                    ) : (
                      <Button
                        variant="secondary"
                        size="small"
                        aria-label={`Pin ${label} to Home`}
                        disabled={full || busy(c)}
                        onClick={() => pin.mutate(c)}
                      >
                        Pin
                      </Button>
                    )
                  }
                />
              )
            })}
            {track && <div className="metric-candidate__track">{track}</div>}
          </div>
        )}
      </div>
    </DialogShell>
  )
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

export function Tiles({
  client,
  isAdmin = false,
  editing = false,
  results = [],
  brand = 'Agnes',
  onTrack,
}: {
  client: Client
  isAdmin?: boolean
  editing?: boolean
  results?: AgentResult[]
  brand?: string
  onTrack?: (text: string) => void
}) {
  const queryClient = useQueryClient()
  const [adding, setAdding] = useState(false)
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const reorder = useMutation({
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
    mutationFn: (pin: HomePin) => client.unpin(pin.id),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: PINS_KEY }),
  })
  const list = pins.data?.pins ?? []
  const limit = pins.data?.limit ?? 8
  const suggested = suggestedNumbers(results, ROW - list.length)
  const filled = list.length + suggested.length
  const canAdd = list.length < limit
  const addTile = canAdd && list.length < ROW && filled % ROW !== 0
  const starters = useQuery({
    queryKey: CANDIDATES_KEY,
    queryFn: client.candidates,
    enabled: pins.isSuccess && filled === 0,
    select: (rows: TileCandidate[]) => rows.filter((c) => !c.pinned),
  })
  const pinStarter = useMutation({
    mutationFn: (c: TileCandidate) => client.pin(c.artifact_id, c.query_name),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PINS_KEY })
      void queryClient.invalidateQueries({ queryKey: CANDIDATES_KEY })
    },
    onError: () => toast.error('Could not pin this number. Try again.'),
  })
  const tiles = useQueries({
    queries: list.map((pin) => tileQuery(client, pin)),
  })
  const waiting = list.filter(
    (pin, i) => pin.available && !tiles[i]?.data && waitsForApproval(apiErrorCode(tiles[i]?.error)),
  )
  const grouped = waiting.length >= 2 ? new Set(waiting.map((pin) => pin.id)) : new Set<string>()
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
    const order = list.map((p) => p.id)
    unpin.mutate(pin, {
      onSuccess: () =>
        toast(`Removed “${tileLabel(pin.query_name, pin.query_description)}” from Home`, '', {
          action: {
            label: 'Undo',
            onClick: () =>
              void client
                .pin(pin.artifact_id, pin.query_name)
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
                  ? undefined
                  : 'An admin approves each artifact’s live data before its numbers show.'
              }
              action={
                isAdmin ? (
                  <AppLink
                    href={reviewHref(waiting.map((p) => p.artifact_id))}
                    className="landing-card__link"
                  >
                    Review and approve
                  </AppLink>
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
        node: <PinnedTile pin={pin} data={tiles[index]!} isAdmin={isAdmin} onRemove={remove} />,
      },
    ]
  })
  return (
    <LandingSection
      id={NUMBERS_ID}
      title="Your numbers"
      aside={
        canAdd && filled > 0 && !addTile ? (
          <Button
            variant="invisible"
            size="small"
            aria-label="Add a number"
            onClick={() => setAdding(true)}
          >
            <Plus size={14} aria-hidden />
            Add
          </Button>
        ) : undefined
      }
    >
      {pins.isPending ? (
        <MetricTileGrid label="Your numbers">
          {[0, 1, 2, 3].map((i) => (
            <MetricTile key={i} label="Loading" state={{ kind: 'loading' }} />
          ))}
        </MetricTileGrid>
      ) : pins.isError ? (
        <SectionFailed title="Your numbers didn’t load" onRetry={() => void pins.refetch()} />
      ) : filled === 0 ? (
        <>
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
          {(starters.data ?? []).length > 0 && (
            <MetricTileGrid label="Numbers you could pin">
              {(starters.data ?? []).slice(0, 4).map((c) => (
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
      ) : (
        <LandingArrange
          kind="tiles"
          label="Your numbers"
          items={cells}
          editing={editing && cells.length > 1}
          onReorder={arrange}
          trailing={
            <>
              {suggested.map((n) => (
                <MetricTileSuggested
                  key={n.key}
                  label={n.label}
                  value={n.value}
                  href={n.href}
                  at={n.at}
                  change={n.change}
                  stale={n.stale}
                  tagHint={
                    n.stale
                      ? 'The latest run failed, so this is from the last report that finished'
                      : 'From your agent’s latest report. Pin a number to keep it live.'
                  }
                />
              ))}
              {addTile && (
                <MetricTileAdd
                  label="Add a number"
                  hint="Pin one from an artifact with live data"
                  onClick={() => setAdding(true)}
                />
              )}
            </>
          }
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
  )
}
