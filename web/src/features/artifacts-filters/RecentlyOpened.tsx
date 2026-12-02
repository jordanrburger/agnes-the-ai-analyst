import { Button, FormGroup, SearchInput } from '@keboola/design'
import { Lock, XIcon } from '@keboola/design/icons'
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query'
import { useEffect, useState, type CSSProperties, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  ConfirmAction,
  DialogShell,
  IconButton,
  ListRow,
  LoadMore,
  Segmented,
  StateView,
} from '../../patterns'
import { KindSketch } from '../../patterns/KindSketch'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import { StatusMark } from '../../patterns/StatusMark'
import { sketchKind } from './ArtifactPreview'
import { artifactStatusWord } from '../artifact-detail/settings'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { Timestamp } from '../../patterns/Timestamp'
import { formatAbsolute, isRecent } from '../../patterns/timeFormat'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import {
  RECENT_KEYS,
  type RecentApi,
  type RecentArtifact,
  type RecentArtifactsPage,
  type RecentSettings,
} from './recentApi'

const NO_ACCESS = 'No longer available to you'
const NO_ACCESS_HINT =
  'You lost access to this artifact. It shows again if someone shares it with you.'
const DAY_MS = 86_400_000
const RETENTION_FIELD = 'recent-history-retention'

type HistoryData = InfiniteData<RecentArtifactsPage, string | undefined>

function rowTitle(row: RecentArtifact): string {
  return row.accessible ? row.title || 'Untitled artifact' : NO_ACCESS
}

export function matchesHistory(row: RecentArtifact, query: string): boolean {
  if (!query.trim()) return true
  if (!row.accessible) return false
  return matchesAllTerms([rowTitle(row), row.owner_name ?? ''], query)
}

const THUMB = { wide: { width: 96, height: 72 }, narrow: { width: 64, height: 48 } } as const
const SKETCH_SCALE = 3
const UPDATED_INK: CSSProperties = { color: 'var(--ds-primary)' }
const UPDATED_DOT: CSSProperties = { width: 6, height: 6, background: 'currentColor' }
const COVER_TOP: CSSProperties = { objectPosition: 'top' }
const COVER_BACKDROP: CSSProperties = {
  filter: 'blur(10px) saturate(1.1)',
  transform: 'scale(1.3)',
}

function thumbFrame(width: number, height: number): CSSProperties {
  return {
    width,
    height,
    background: 'var(--ds-surface-dim, var(--ds-surface))',
    boxShadow: 'inset 0 0 0 1px var(--ds-border)',
  }
}

function sketchStage(width: number, height: number): CSSProperties {
  return {
    width: width * SKETCH_SCALE,
    height: height * SKETCH_SCALE,
    transform: `scale(${1 / SKETCH_SCALE})`,
    transformOrigin: 'top left',
  }
}

export function updatedSinceOpened(row: RecentArtifact, me: string | null): boolean {
  if (!row.accessible || row.changed_since_opened !== true) return false
  return !(me && row.owner_user_id === me)
}

function updatedMark(label: string): ReactNode {
  return (
    <span key="updated" className="tw:inline-flex tw:items-center tw:gap-1.5" style={UPDATED_INK}>
      <span aria-hidden className="tw:inline-block tw:rounded-full" style={UPDATED_DOT} />
      {label}
    </span>
  )
}

function RecentByline({
  row,
  me,
  opened,
  statusOn,
}: {
  row: RecentArtifact
  me: string | null
  opened?: ReactNode
  statusOn: boolean
}) {
  const short = opened != null
  const mine = Boolean(me) && row.owner_user_id === me
  const owner = mine ? 'You' : row.owner_name
  const updated = updatedSinceOpened(row, me)
  const parts: ReactNode[] = [
    ...(owner
      ? [
          <span
            key="owner"
            className="tw:inline-flex tw:min-w-0 tw:shrink tw:items-center tw:gap-1.5"
          >
            <PersonAvatar aria-hidden user={{ name: row.owner_name ?? owner }} size={16} />
            <span className="tw:truncate" title={owner}>
              {owner}
            </span>
          </span>,
        ]
      : []),
    ...(statusOn && artifactStatusWord(row.status) === 'Final'
      ? [<StatusMark key="final" tone="ready" label="Final" />]
      : []),
    ...(updated && !short ? [updatedMark('Updated since you opened')] : []),
  ]
  const line = parts.length > 0 && (
    <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-2 tw:overflow-hidden tw:whitespace-nowrap">
      {parts.map((part, index) => (
        <span
          key={index}
          className={`tw:inline-flex tw:items-center tw:gap-2 ${index === 0 ? 'tw:min-w-0 tw:shrink' : 'tw:shrink-0'}`}
        >
          {index > 0 && (
            <span aria-hidden className="tw:text-muted-foreground">
              ·
            </span>
          )}
          {part}
        </span>
      ))}
    </span>
  )
  if (!opened) return line || null
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
      {line}
      <span className="tw:flex tw:items-center tw:gap-2 tw:whitespace-nowrap">
        <span>{opened}</span>
        {updated && (
          <>
            <span aria-hidden className="tw:text-muted-foreground">
              ·
            </span>
            {updatedMark('Updated')}
          </>
        )}
      </span>
    </span>
  )
}

function recentCover(row: RecentArtifact): string | null {
  if (!row.cover_url || !row.cover_source || row.cover_source === 'generated') return null
  return row.cover_url
}

function RecentThumb({ row, narrow }: { row: RecentArtifact; narrow: boolean }) {
  const cover = recentCover(row)
  const { width: THUMB_WIDTH, height: THUMB_HEIGHT } = narrow ? THUMB.narrow : THUMB.wide
  return (
    <span
      aria-hidden
      data-recent-thumb={cover ? 'cover' : 'sketch'}
      className="tw:relative tw:block tw:overflow-hidden tw:rounded-md"
      style={thumbFrame(THUMB_WIDTH, THUMB_HEIGHT)}
    >
      {cover && row.cover_source === 'rendered' ? (
        <img
          src={`${cover}&w=480`}
          alt=""
          width={THUMB_WIDTH}
          height={THUMB_HEIGHT}
          loading="lazy"
          decoding="async"
          className="tw:block tw:h-full tw:w-full tw:object-cover"
          style={COVER_TOP}
        />
      ) : cover ? (
        <>
          <img
            src={`${cover}&w=480`}
            alt=""
            loading="lazy"
            decoding="async"
            className="tw:absolute tw:inset-0 tw:h-full tw:w-full tw:object-cover"
            style={COVER_BACKDROP}
          />
          <img
            src={`${cover}&w=480`}
            alt=""
            width={THUMB_WIDTH}
            height={THUMB_HEIGHT}
            loading="lazy"
            decoding="async"
            className="tw:relative tw:block tw:h-full tw:w-full tw:object-contain"
          />
        </>
      ) : (
        <span
          className="tw:absolute tw:top-0 tw:left-0 tw:block"
          style={sketchStage(THUMB_WIDTH, THUMB_HEIGHT)}
        >
          <KindSketch
            kind={sketchKind({
              content_kind: row.content_kind === 'sheet' ? 'sheet' : undefined,
              presentation: row.presentation,
              data_mode: row.data_mode,
              verifiable_numbers: row.verifiable_numbers ?? undefined,
            })}
            seed={row.artifact_id}
            title={row.title ?? undefined}
          />
        </span>
      )}
    </span>
  )
}

function RecentRow({
  row,
  me,
  narrow,
  statusOn,
  removing,
  onRemove,
}: {
  row: RecentArtifact
  me: string | null
  narrow: boolean
  statusOn: boolean
  removing: boolean
  onRemove: (row: RecentArtifact) => void
}) {
  const title = rowTitle(row)
  const opened = (
    <>
      Opened{' '}
      <Timestamp
        value={row.last_opened_at}
        focusable={false}
        label={isRecent(row.last_opened_at) ? undefined : formatAbsolute(row.last_opened_at)}
      />
    </>
  )
  const meta = narrow ? undefined : opened
  const action = (
    <IconButton
      variant="invisible"
      size="icon"
      label={row.accessible ? `Remove “${title}” from history` : 'Remove from history'}
      tooltip="Remove from history"
      disabled={removing}
      onClick={() => onRemove(row)}
    >
      <XIcon aria-hidden size={16} />
    </IconButton>
  )
  const href = row.web_url ?? row.reader_url ?? null
  if (!row.accessible)
    return (
      <ListRow
        interactive={false}
        muted
        size="large"
        mark={
          <span
            aria-hidden
            className={`tw:flex tw:items-center tw:justify-center tw:text-muted-foreground ${narrow ? 'tw:w-16' : 'tw:w-24'}`}
          >
            <Lock size={16} />
          </span>
        }
        title={title}
        tooltip={NO_ACCESS_HINT}
        sub={narrow ? opened : undefined}
        meta={meta}
        action={action}
        actionReveal="hover"
      />
    )
  if (!href)
    return (
      <ListRow
        interactive={false}
        size="large"
        mark={<RecentThumb row={row} narrow={narrow} />}
        title={title}
        tooltip={title}
        sub={
          <RecentByline
            row={row}
            me={me}
            opened={narrow ? opened : undefined}
            statusOn={statusOn}
          />
        }
        meta={meta}
        action={action}
        actionReveal="hover"
      />
    )
  return (
    <ListRow
      href={href}
      newTab={!row.web_url}
      size="large"
      mark={<RecentThumb row={row} narrow={narrow} />}
      title={title}
      tooltip={title}
      sub={
        <RecentByline row={row} me={me} opened={narrow ? opened : undefined} statusOn={statusOn} />
      }
      meta={meta}
      action={action}
      actionReveal="hover"
    />
  )
}

const PRESET_DAYS = [7, 30, 90]

export function retentionChoices(settings: RecentSettings): number[] {
  const max = settings.server_retention_days
  const days = new Set(PRESET_DAYS.filter((d) => d <= max))
  days.add(max)
  if (settings.user_retention_days !== null && settings.user_retention_days <= max)
    days.add(settings.user_retention_days)
  return [...days].sort((a, b) => a - b)
}

function HistorySettingsDialog({
  settings,
  saving,
  error,
  hasHistory,
  onSave,
  onClear,
  onClose,
}: {
  settings: RecentSettings
  saving: boolean
  error?: string
  hasHistory: boolean
  onSave: (days: number | null) => void
  onClear: () => void
  onClose: () => void
}) {
  const max = settings.server_retention_days
  const [days, setDays] = useState<number>(Math.min(settings.effective_retention_days, max))
  const chosen = days === max ? null : days
  const changed = chosen !== settings.user_retention_days
  return (
    <DialogShell
      open
      title="History settings"
      body="Choose how many days your Recently opened history keeps an artifact."
      dirty={changed}
      initialFocusId={RETENTION_FIELD}
      onDismiss={saving ? () => undefined : onClose}
      actions={
        <>
          <Button
            type="button"
            variant="invisible"
            className="tw:mr-auto"
            disabled={saving || !hasHistory}
            disabledReason={saving || hasHistory ? undefined : 'Your history is already empty.'}
            onClick={onClear}
          >
            Clear history…
          </Button>
          <Button type="button" variant="invisible" disabled={saving} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={saving || !changed}
            disabledReason={saving || changed ? undefined : 'This is already your setting.'}
            onClick={() => onSave(chosen)}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={error ? 'error' : undefined}>
        <Segmented
          type="single"
          size="small"
          aria-label="Days to keep your history"
          value={String(days)}
          disabled={saving}
          onValueChange={(next: string) => next && setDays(Number(next))}
        >
          {retentionChoices(settings).map((d) => (
            <Segmented.Item key={d} id={d === days ? RETENTION_FIELD : undefined} value={String(d)}>
              {d === max ? `${pluralize(d, 'day')} (default)` : pluralize(d, 'day')}
            </Segmented.Item>
          ))}
        </Segmented>
        <FormGroup.Help>{`${pluralize(max, 'day')} is the longest your admin allows.`}</FormGroup.Help>
        {error && <FormGroup.Error>{error}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}

export interface RecentlyOpenedParts {
  toolbar: ReactNode
  search: ReactNode
  actions: ReactNode
  view: ReactNode
  count: number | undefined
}

export function useRecentlyOpened(
  api: RecentApi,
  active: boolean,
  query: string,
  setQuery: (next: string) => void,
  me: string | null = null,
  narrow = false,
  statusOn = true,
): RecentlyOpenedParts {
  const queryClient = useQueryClient()
  const history = useInfiniteQuery({
    queryKey: RECENT_KEYS.list,
    queryFn: ({ pageParam }) => api.list(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled: active,
  })
  const settings = useQuery({
    queryKey: RECENT_KEYS.settings,
    queryFn: api.settings,
    enabled: active,
  })
  const settle = async (keep: (row: RecentArtifact) => boolean) => {
    await queryClient.cancelQueries({ queryKey: RECENT_KEYS.list })
    queryClient.setQueryData<HistoryData>(RECENT_KEYS.list, (data) =>
      data && data.pages[0]
        ? {
            pages: [
              {
                ...data.pages[0],
                items: data.pages.flatMap((page) => page.items).filter(keep),
                next_cursor: null,
              },
            ],
            pageParams: [undefined],
          }
        : data,
    )
    await queryClient.invalidateQueries({ queryKey: RECENT_KEYS.list })
  }
  const [cleared, setCleared] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [editing, setEditing] = useState(false)
  const [removing, setRemoving] = useState<ReadonlySet<string>>(new Set())
  const [forgetting, setForgetting] = useState<RecentArtifact | null>(null)
  const clear = useMutation({
    mutationFn: api.clearHistory,
    meta: { errorShownInline: true },
    onSuccess: () => {
      setConfirming(false)
      setCleared(true)
      setQuery('')
      toast.success('History cleared')
      return settle(() => false)
    },
  })
  const remove = useMutation({
    mutationFn: (row: RecentArtifact) => api.remove(row.artifact_id),
    onMutate: (row) => setRemoving((prev) => new Set(prev).add(row.artifact_id)),
    onSuccess: (_data, row) => {
      toast.success(
        row.accessible
          ? `Removed “${rowTitle(row)}” from your history`
          : 'Removed from your history',
      )
      return settle((other) => other.artifact_id !== row.artifact_id)
    },
    onError: (error) => toast.error(humanError(error)),
    onSettled: (_data, _error, row) =>
      setRemoving((prev) => {
        const next = new Set(prev)
        next.delete(row.artifact_id)
        return next
      }),
  })
  const retention = useMutation({
    mutationFn: api.setRetention,
    meta: { errorShownInline: true },
    onSuccess: async (saved) => {
      await queryClient.cancelQueries({ queryKey: RECENT_KEYS.settings })
      queryClient.setQueryData(RECENT_KEYS.settings, saved)
      setEditing(false)
      toast.success(
        `Your history is now kept for ${pluralize(saved.effective_retention_days, 'day')}`,
      )
      const cutoff = Date.now() - saved.effective_retention_days * DAY_MS
      return settle((row) => Date.parse(row.last_opened_at) >= cutoff)
    },
  })
  const rows = history.data?.pages.flatMap((page) => page.items) ?? []
  const shown = rows.filter((row) => matchesHistory(row, query))
  const searching = query.trim() !== ''
  const { hasNextPage, isFetching, isFetchNextPageError, fetchNextPage } = history
  useEffect(() => {
    if (active && searching && hasNextPage && !isFetching && !isFetchNextPageError)
      void fetchNextPage()
  }, [active, searching, hasNextPage, isFetching, isFetchNextPageError, fetchNextPage])
  const empty = history.isSuccess && rows.length === 0
  const changing = clear.isPending || retention.isPending || removing.size > 0
  const count = !history.isSuccess || history.hasNextPage ? undefined : rows.length
  const searchInput = (
    <SearchInput
      className="fbar__search-input"
      role="searchbox"
      aria-label="Find in history"
      placeholder="Find in history"
      autoComplete="off"
      value={query}
      disableDebounce
      allowClear
      disabled={empty}
      onValueChange={setQuery}
    />
  )
  const actions = (
    <Button
      type="button"
      variant="secondary"
      disabled={!settings.data}
      disabledReason={
        settings.data
          ? undefined
          : settings.isError
            ? 'Your history settings could not be loaded. Reload the page.'
            : 'Your history settings are still loading.'
      }
      onClick={() => {
        retention.reset()
        setEditing(true)
      }}
    >
      History settings
    </Button>
  )
  const toolbar = (
    <>
      <div className="fbar__search" role="search" style={{ flexBasis: 180 }}>
        {searchInput}
      </div>
      <span className="fbar__end">{actions}</span>
    </>
  )
  const view = (
    <>
      {history.isPending ? (
        <StateView state="loading" message="Loading your Recently opened history…" />
      ) : history.isError ? (
        <StateView
          state="failed"
          message="Your Recently opened history could not be loaded."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void history.refetch()}
            >
              Try again
            </Button>
          }
        />
      ) : empty ? (
        cleared ? (
          <StateView
            size="page"
            state="empty"
            title="History cleared"
            message="Artifacts you open from now on show up here, newest first."
          />
        ) : (
          <StateView
            size="page"
            state="empty"
            title="Nothing opened yet"
            message="Artifacts you open in the browser show up here, newest first. Only you see this list."
          />
        )
      ) : (
        <>
          {shown.length === 0 ? (
            <StateView
              state="nothing_found"
              message={
                history.hasNextPage
                  ? `Nothing loaded matches “${query.trim()}”. Load more to look further back.`
                  : `Nothing in your history matches “${query.trim()}”.`
              }
              action={
                <Button type="button" variant="secondary" size="small" onClick={() => setQuery('')}>
                  Clear search
                </Button>
              }
            />
          ) : (
            <div role="list" aria-label="Recently opened artifacts">
              {shown.map((row) => (
                <div role="listitem" key={row.artifact_id}>
                  <RecentRow
                    row={row}
                    me={me}
                    narrow={narrow}
                    statusOn={statusOn}
                    removing={removing.has(row.artifact_id)}
                    onRemove={(target) => {
                      if (removing.has(target.artifact_id)) return
                      if (target.accessible) remove.mutate(target)
                      else setForgetting(target)
                    }}
                  />
                </div>
              ))}
            </div>
          )}
          <LoadMore
            hasMore={history.hasNextPage}
            busy={history.isFetching || changing}
            onLoad={() => {
              if (!history.isFetching && !changing) void history.fetchNextPage()
            }}
          />
        </>
      )}
      {editing && settings.data ? (
        <HistorySettingsDialog
          settings={settings.data}
          saving={retention.isPending}
          error={retention.error ? humanError(retention.error) : undefined}
          hasHistory={rows.length > 0}
          onSave={(days) => retention.mutate(days)}
          onClear={() => {
            setEditing(false)
            if (!clear.isPending) clear.reset()
            setConfirming(true)
          }}
          onClose={() => setEditing(false)}
        />
      ) : null}
      <ConfirmAction
        open={forgetting !== null}
        title="Remove this artifact from your history?"
        body="You no longer have access to this artifact, so you cannot open it to bring it back to this list. The artifact itself is not touched."
        confirmLabel="Remove"
        busy={false}
        onCancel={() => setForgetting(null)}
        onConfirm={() => {
          if (forgetting && !removing.has(forgetting.artifact_id)) remove.mutate(forgetting)
          setForgetting(null)
        }}
      />
      <ConfirmAction
        open={confirming}
        title="Clear your history?"
        body="Recently opened empties. The artifacts themselves don’t change."
        confirmLabel="Clear history"
        busyLabel="Clearing…"
        busy={clear.isPending}
        error={clear.error ? humanError(clear.error) : undefined}
        onCancel={() => setConfirming(false)}
        onConfirm={() => {
          if (!clear.isPending) clear.mutate()
        }}
      />
    </>
  )
  return { toolbar, search: searchInput, actions, view, count }
}
