import { Button, FormGroup, Label } from '@keboola/design'
import { Lock, XIcon } from '@keboola/design/icons'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, IconButton, ListRow, LoadMore, StateView, Timestamp } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { RECENT_KEYS, type RecentApi, type RecentArtifact, type RecentSettings } from './recentApi'

const NO_ACCESS = 'You no longer have access'

function rowTitle(row: RecentArtifact): string {
  return (row.accessible ? row.title : row.title_seen) || 'Untitled artifact'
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
      label={`Remove “${title}” from history`}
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
        sub={NO_ACCESS}
        meta={meta}
        action={action}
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
    />
  )
}

function retentionText(settings: RecentSettings): string {
  const kept = `Kept for ${pluralize(settings.effective_retention_days, 'day')}`
  const server = pluralize(settings.server_retention_days, 'day')
  return settings.user_retention_days === null
    ? `${kept}, this instance’s default. A shorter time deletes older entries straight away.`
    : `${kept}, your choice. This instance keeps up to ${server}; a shorter time deletes older entries straight away.`
}

function RetentionControl({
  settings,
  saving,
  error,
  onSave,
}: {
  settings: RecentSettings
  saving: boolean
  error?: string
  onSave: (days: number | null) => void
}) {
  const [draft, setDraft] = useState(String(settings.effective_retention_days))
  const days = /^\d+$/.test(draft.trim()) ? Number(draft.trim()) : null
  const valid = days !== null && days >= 1 && days <= settings.server_retention_days
  const changed = days !== settings.effective_retention_days
  const problem =
    changed && !valid
      ? `Choose a whole number of days from 1 to ${settings.server_retention_days}.`
      : error
  return (
    <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-2">
      <FormGroup state={problem ? 'error' : undefined}>
        <Label htmlFor="recent-retention-days">Keep my history for</Label>
        <FormGroup.TextInput
          id="recent-retention-days"
          inputMode="numeric"
          value={draft}
          rightSuffix="days"
          autoComplete="off"
          disabled={saving}
          onValueChange={setDraft}
        />
        <FormGroup.Help>
          {retentionText(settings)}
          {settings.note ? ` ${settings.note}` : ''}
        </FormGroup.Help>
        {problem && <FormGroup.Error>{problem}</FormGroup.Error>}
      </FormGroup>
      {changed && valid && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={saving}
          onClick={() => onSave(days)}
        >
          Save
        </Button>
      )}
      {settings.user_retention_days !== null && (
        <Button
          type="button"
          variant="inline"
          size="small"
          disabled={saving}
          onClick={() => onSave(null)}
        >
          Follow server default
        </Button>
      )}
    </div>
  )
}

export function RecentlyOpened({ api }: { api: RecentApi }) {
  const queryClient = useQueryClient()
  const history = useInfiniteQuery({
    queryKey: RECENT_KEYS.list,
    queryFn: ({ pageParam }) => api.list(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const settings = useQuery({ queryKey: RECENT_KEYS.settings, queryFn: api.settings })
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: RECENT_KEYS.list }),
      queryClient.invalidateQueries({ queryKey: RECENT_KEYS.settings }),
    ])
  const [confirming, setConfirming] = useState(false)
  const clear = useMutation({
    mutationFn: api.clearHistory,
    meta: { errorShownInline: true },
    onSuccess: () => {
      setConfirming(false)
      toast.success('Cleared your Recently opened history')
      return refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (row: RecentArtifact) => api.remove(row.artifact_id),
    onSuccess: (_data, row) => {
      toast.success(`Removed “${rowTitle(row)}” from your history`)
      return refresh()
    },
    onError: (error) => toast.error(humanError(error)),
  })
  const retention = useMutation({
    mutationFn: api.setRetention,
    meta: { errorShownInline: true },
    onSuccess: (saved) => {
      queryClient.setQueryData(RECENT_KEYS.settings, saved)
      toast.success(
        saved.user_retention_days === null
          ? `Your history now follows this instance’s ${pluralize(saved.server_retention_days, 'day')}`
          : `Your history is now kept for ${pluralize(saved.effective_retention_days, 'day')}`,
      )
      return refresh()
    },
  })
  const rows = history.data?.pages.flatMap((page) => page.items) ?? []
  const empty = history.isSuccess && rows.length === 0
  const removingId = remove.isPending ? remove.variables?.artifact_id : undefined
  return (
    <>
      <div className="tw:flex tw:flex-wrap tw:items-start tw:justify-between tw:gap-3">
        {settings.data ? (
          <RetentionControl
            key={`${settings.data.user_retention_days}-${settings.data.server_retention_days}`}
            settings={settings.data}
            saving={retention.isPending}
            error={retention.error ? humanError(retention.error) : undefined}
            onSave={(days) => retention.mutate(days)}
          />
        ) : settings.isError ? (
          <StateView
            state="failed"
            message="Your history settings could not be loaded."
            action={
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => void settings.refetch()}
              >
                Try again
              </Button>
            }
          />
        ) : null}
        {rows.length > 0 && (
          <Button type="button" variant="danger" size="small" onClick={() => setConfirming(true)}>
            Clear history
          </Button>
        )}
      </div>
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
        <StateView
          size="page"
          state="empty"
          title="Nothing opened yet"
          message="Artifacts you open in the browser show up here, newest first. Only you see this list."
        />
      ) : (
        <>
          <div role="list" aria-label="Recently opened artifacts">
            {rows.map((row) => (
              <div role="listitem" key={row.artifact_id}>
                <RecentRow
                  row={row}
                  removing={removingId === row.artifact_id}
                  onRemove={(target) => remove.mutate(target)}
                />
              </div>
            ))}
          </div>
          <LoadMore
            hasMore={history.hasNextPage}
            busy={history.isFetchingNextPage}
            onLoad={() => void history.fetchNextPage()}
          />
        </>
      )}
      <ConfirmAction
        open={confirming}
        title="Clear your Recently opened history?"
        body="Every artifact goes off this list at once. This cannot be undone; the artifacts themselves are not touched."
        confirmLabel="Clear history"
        busyLabel="Clearing…"
        busy={clear.isPending}
        error={clear.error ? humanError(clear.error) : undefined}
        onCancel={() => {
          setConfirming(false)
          clear.reset()
        }}
        onConfirm={() => clear.mutate()}
      />
    </>
  )
}
