import { Button } from '@keboola/design'
import { ChartLine } from '@keboola/design/icons'
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import {
  AppLink,
  DialogShell,
  ListRow,
  LandingSection,
  MetricTile,
  MetricTileAdd,
  MetricTileGrid,
  MetricTileNotice,
  MetricTileSuggested,
  SectionEmpty,
  StateView,
  matchesAllTerms,
  type OverflowMenuItem,
} from '../../patterns'
import { DebouncedSearchInput } from '../../patterns/DebouncedSearchInput'
import { toast } from '../../patterns/toast'
import {
  PINS_KEY,
  type AgentResult,
  type HomePin,
  type TileCandidate,
  type TileData,
  type homeDashboardApi,
} from './api'
import { askInChat } from './HomeAsk'
import { NUMBERS_ID, suggestedNumbers } from './model'
import {
  reviewHref,
  tileBlocked,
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
}

type TileQuery = UseQueryResult<TileData>

function failureReason(error: unknown): string {
  const detail = error instanceof ApiError ? error.detail : undefined
  const message =
    detail && typeof detail === 'object' && 'message' in detail
      ? (detail as { message?: unknown }).message
      : undefined
  return typeof message === 'string' && message ? message : humanError(error)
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

function PinnedTile({
  pin,
  data,
  isAdmin,
  index,
  count,
  onMove,
  onRemove,
}: {
  pin: HomePin
  data: TileQuery
  isAdmin: boolean
  index: number
  count: number
  onMove: (pin: HomePin, delta: -1 | 1) => void
  onRemove: (pin: HomePin) => void
}) {
  const label = tileLabel(pin.query_name, pin.query_description)
  const source = `/artifacts/${encodeURIComponent(pin.artifact_id)}`
  const menu: OverflowMenuItem[] = [
    ...(pin.available ? [{ label: 'Open', href: source }] : []),
    ...(pin.available
      ? [{ label: 'Ask why', onSelect: () => askInChat(whyQuestion(label, pin)) }]
      : []),
    {
      label: 'Move earlier',
      onSelect: () => onMove(pin, -1),
      disabled: index === 0,
      separator: true,
    },
    { label: 'Move later', onSelect: () => onMove(pin, 1), disabled: index === count - 1 },
    { label: 'Remove from Home', onSelect: () => onRemove(pin), danger: true },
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
  if (!value) {
    const code = apiErrorCode(data.error)
    const blocked = tileBlocked(code)
    const known = blocked.title !== tileBlocked(undefined).title
    return (
      <MetricTile
        label={label}
        menu={menu}
        source={{ label: pin.artifact_title ?? 'Artifact', href: source }}
        state={
          known
            ? {
                kind: 'unavailable',
                title: blocked.title,
                message: blocked.message,
                action: waitsForApproval(code) ? (
                  <ReviewLink href={source} isAdmin={isAdmin} />
                ) : undefined,
              }
            : {
                kind: 'unavailable',
                title: failureReason(data.error),
                message: failureReason(data.error),
                action: (
                  <Button variant="secondary" size="small" onClick={() => void data.refetch()}>
                    Retry
                  </Button>
                ),
              }
        }
      />
    )
  }
  const view = tileView(value)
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
      source={{ label: value.title ?? pin.artifact_title ?? 'Artifact', href: source }}
    />
  )
}

function AddTileDialog({
  open,
  client,
  full,
  onClose,
}: {
  open: boolean
  client: Client
  full: boolean
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [term, setTerm] = useState('')
  const candidates = useQuery({
    queryKey: CANDIDATES_KEY,
    queryFn: client.candidates,
    enabled: open,
  })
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
  const shown = useMemo(
    () =>
      (candidates.data ?? []).filter((c) =>
        matchesAllTerms([c.artifact_title ?? '', c.query_name, c.description ?? ''], term),
      ),
    [candidates.data, term],
  )
  return (
    <DialogShell
      open={open}
      title="Add a number to Home"
      size="large"
      onDismiss={onClose}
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
          <StateView
            state="empty"
            message="No artifact you can open has live data yet. Ask Agnes to build a dashboard with live numbers, then pin them here."
          />
        ) : shown.length === 0 ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-1">
            {shown.map((c) => (
              <ListRow
                key={`${c.artifact_id}:${c.query_name}`}
                title={tileLabel(c.query_name, c.description)}
                sub={[
                  c.artifact_title ?? 'Artifact',
                  c.description !== tileLabel(c.query_name, c.description) && c.description,
                ]
                  .filter(Boolean)
                  .join(' · ')}
                action={
                  c.pinned ? (
                    <span className="tw:text-sm tw:text-muted-foreground">On Home</span>
                  ) : (
                    <Button
                      variant="secondary"
                      size="small"
                      aria-label={`Pin ${tileLabel(c.query_name, c.description)} to Home`}
                      disabled={full || pin.isPending}
                      onClick={() => pin.mutate(c)}
                    >
                      Pin
                    </Button>
                  )
                }
              />
            ))}
          </div>
        )}
      </div>
    </DialogShell>
  )
}

const ROW = 4

export function Tiles({
  client,
  isAdmin = false,
  results = [],
}: {
  client: Client
  isAdmin?: boolean
  results?: AgentResult[]
}) {
  const queryClient = useQueryClient()
  const [adding, setAdding] = useState(false)
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const reorder = useMutation({
    mutationFn: (ids: string[]) => client.reorder(ids),
    onSuccess: (data) => queryClient.setQueryData(PINS_KEY, data),
    onError: () => toast.error('Could not move the tile. Try again.'),
  })
  const unpin = useMutation({
    mutationFn: (pin: HomePin) => client.unpin(pin.id),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: PINS_KEY }),
  })
  const list = pins.data?.pins ?? []
  const limit = pins.data?.limit ?? 8
  const suggested = suggestedNumbers(results, ROW - list.length)
  const filled = list.length + suggested.length
  const roomForAdd = list.length < limit && filled % ROW !== 0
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
    queries: list.map((pin) => ({
      queryKey: ['home-dashboard', 'tile', pin.artifact_id, pin.query_name],
      queryFn: () => client.tileData(pin.artifact_id, pin.query_name),
      enabled: pin.available,
      initialData: pin.last_value ?? undefined,
      initialDataUpdatedAt: 0,
      staleTime: 60_000,
      retry: false,
    })),
  })
  const waiting = list.filter(
    (pin, i) => pin.available && !tiles[i]?.data && waitsForApproval(apiErrorCode(tiles[i]?.error)),
  )
  const grouped = waiting.length >= 2 ? new Set(waiting.map((pin) => pin.id)) : new Set<string>()
  const move = (pin: HomePin, delta: -1 | 1) => {
    const ids = list.map((p) => p.id)
    const from = ids.indexOf(pin.id)
    const to = from + delta
    if (to < 0 || to >= ids.length) return
    ;[ids[from], ids[to]] = [ids[to]!, ids[from]!]
    reorder.mutate(ids)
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
                .then((data) => queryClient.setQueryData(PINS_KEY, data))
                .catch(() => toast.error('Could not put the tile back.')),
          },
        }),
      onError: () => toast.error('Could not remove the tile. Try again.'),
    })
  }
  return (
    <LandingSection
      id={NUMBERS_ID}
      title="Your numbers"
      aside={
        list.length < limit && filled > 0 && !roomForAdd ? (
          <Button variant="invisible" size="small" onClick={() => setAdding(true)}>
            Add a number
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
        <StateView state="failed" message="Your numbers could not be loaded." />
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
        <MetricTileGrid label="Your numbers">
          {list.map((pin, index) => {
            if (grouped.has(pin.id)) {
              if (pin.id !== waiting[0]?.id) return null
              return (
                <MetricTileNotice
                  key="waiting"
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
              )
            }
            return (
              <PinnedTile
                key={pin.id}
                pin={pin}
                data={tiles[index]!}
                isAdmin={isAdmin}
                index={index}
                count={list.length}
                onMove={move}
                onRemove={remove}
              />
            )
          })}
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
          {roomForAdd && (
            <MetricTileAdd
              label="Add a number"
              hint="Pin one from an artifact with live data"
              onClick={() => setAdding(true)}
            />
          )}
        </MetricTileGrid>
      )}
      <AddTileDialog
        open={adding}
        client={client}
        full={list.length >= limit}
        onClose={() => setAdding(false)}
      />
    </LandingSection>
  )
}
