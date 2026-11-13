import { Button, FormGroup, NumberInput, SearchInput } from '@keboola/design'
import { Lock, XIcon } from '@keboola/design/icons'
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  ConfirmAction,
  DialogShell,
  IconButton,
  ListRow,
  LoadMore,
  StateView,
} from '../../patterns'
import { Timestamp } from '../../patterns/Timestamp'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import {
  RECENT_KEYS,
  type RecentApi,
  type RecentArtifact,
  type RecentArtifactsPage,
  type RecentSettings,
} from './recentApi'

const NO_ACCESS = 'You no longer have access'
const NO_ACCESS_HINT = 'Shows again if someone shares it with you.'
const DAY_MS = 86_400_000
const RETENTION_FIELD = 'recent-history-retention'

type HistoryData = InfiniteData<RecentArtifactsPage, string | undefined>

function rowTitle(row: RecentArtifact): string {
  return row.accessible ? row.title || 'Untitled artifact' : NO_ACCESS
}

export function matchesHistory(row: RecentArtifact, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase()
  if (!needle) return true
  const text = row.accessible ? `${rowTitle(row)} ${row.owner_name ?? ''}` : rowTitle(row)
  return text.toLocaleLowerCase().includes(needle)
}

function RecentRow({
  row,
  removing,
  onRemove,
}: {
  row: RecentArtifact
  removing: boolean
  onRemove: (row: RecentArtifact) => void
}) {
  const title = rowTitle(row)
  const meta = (
    <>
      Opened <Timestamp value={row.last_opened_at} focusable={false} />
    </>
  )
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
        mark={<Lock aria-hidden size={16} />}
        title={title}
        tooltip={title}
        sub={NO_ACCESS_HINT}
        meta={meta}
        action={action}
        actionReveal="hover"
      />
    )
  if (!href)
    return (
      <ListRow
        interactive={false}
        title={title}
        tooltip={title}
        sub={row.owner_name ?? undefined}
        meta={meta}
        action={action}
        actionReveal="hover"
      />
    )
  return (
    <ListRow
      href={href}
      newTab={!row.web_url}
      title={title}
      tooltip={title}
      sub={row.owner_name ?? undefined}
      meta={meta}
      action={action}
      actionReveal="hover"
    />
  )
}

function retentionHelp(settings: RecentSettings): string {
  const kept = `Kept for ${pluralize(settings.effective_retention_days, 'day')}`
  const server = pluralize(settings.server_retention_days, 'day')
  const now =
    settings.user_retention_days === null
      ? `${kept}, this instance’s default.`
      : `${kept}, your choice. This instance keeps up to ${server}.`
  const note = settings.note ? ` ${settings.note}` : ''
  return `${now} A shorter time deletes older entries straight away.${note}`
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
  const [days, setDays] = useState<number | null>(settings.effective_retention_days)
  const max = settings.server_retention_days
  const valid = days !== null && Number.isInteger(days) && days >= 1 && days <= max
  const changed = days !== settings.user_retention_days
  const problem = !valid ? `Choose a whole number of days from 1 to ${max}.` : error
  return (
    <DialogShell
      open
      title="History settings"
      body="Choose how many days your Recently opened history keeps an artifact."
      dirty={changed && days !== settings.effective_retention_days}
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
          {settings.user_retention_days !== null && (
            <Button
              type="button"
              variant="secondary"
              disabled={saving}
              onClick={() => onSave(null)}
            >
              Follow server default
            </Button>
          )}
          <Button
            type="button"
            disabled={saving || !valid || !changed}
            disabledReason={
              saving
                ? undefined
                : !valid
                  ? `Choose 1 to ${pluralize(max, 'day')}.`
                  : !changed
                    ? 'This is already your setting.'
                    : undefined
            }
            onClick={() => days !== null && onSave(days)}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={problem ? 'error' : undefined}>
        <NumberInput
          id={RETENTION_FIELD}
          aria-label="Days to keep your history"
          min={1}
          max={max}
          step={1}
          value={days}
          disabled={saving}
          onValueChange={(next) => setDays(next === null ? null : Math.round(next))}
        />
        <FormGroup.Help>{retentionHelp(settings)}</FormGroup.Help>
        {problem && <FormGroup.Error>{problem}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}

export interface RecentlyOpenedParts {
  toolbar: ReactNode
  view: ReactNode
  count: number | undefined
}

export function useRecentlyOpened(
  api: RecentApi,
  active: boolean,
  query: string,
  setQuery: (next: string) => void,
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
        saved.user_retention_days === null
          ? `Your history now follows this instance’s ${pluralize(saved.server_retention_days, 'day')}`
          : `Your history is now kept for ${pluralize(saved.effective_retention_days, 'day')}`,
      )
      const cutoff = Date.now() - saved.effective_retention_days * DAY_MS
      return settle((row) => Date.parse(row.last_opened_at) >= cutoff)
    },
  })
  const rows = history.data?.pages.flatMap((page) => page.items) ?? []
  const shown = rows.filter((row) => matchesHistory(row, query))
  const empty = history.isSuccess && rows.length === 0
  const changing = clear.isPending || retention.isPending || removing.size > 0
  const count = !history.isSuccess || history.hasNextPage ? undefined : rows.length
  const toolbar = (
    <>
      <div className="fbar__search" role="search">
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
      </div>
      <span className="fbar__end">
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
      </span>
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
            clear.reset()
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
  return { toolbar, view, count }
}
