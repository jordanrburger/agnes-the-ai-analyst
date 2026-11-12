import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink } from '../../patterns/AppLink'
import { DialogShell } from '../../patterns/DialogShell'
import { ListRow } from '../../patterns/ListRow'
import { ListSearch } from '../../patterns/LongList'
import { matchesAllTerms } from '../../patterns/quickFilter'
import type { NoteItem } from '../../patterns/Note'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { StateView } from '../../patterns/StateView'
import { StatusMark } from '../../patterns/StatusMark'
import type { StatusTone } from '../../patterns/statusWords'
import { toast } from '../../patterns/toast'
import { cacheApi, warmupInProgress, type WarmupRow, type WarmupState } from './cacheApi'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

const KEY = ['admin-tables', 'cache-warmup']

function rowMark(status: WarmupRow['status']): { tone: StatusTone; label?: string } {
  if (status === 'fresh') return { tone: 'ready' }
  if (status === 'warming') return { tone: 'running' }
  if (status === 'error') return { tone: 'failed' }
  return { tone: 'running', label: 'Queued' }
}

export function warmupSummary(state: WarmupState | undefined): string {
  if (!state || state.state === 'never_run')
    return 'No cache warmup yet — click Re-warm all to start.'
  if (warmupInProgress(state)) return `${state.completed} / ${state.total} fresh — running…`
  return `Last run: ${state.completed} ok, ${pluralize(state.failed, 'error', 'errors')}`
}

function LogRows({ rows }: { rows: WarmupRow[] }) {
  const [term, setTerm] = useState('')
  if (rows.length === 0)
    return <StateView state="empty" message="No log yet. Click Re-warm all to start a run." />
  const shown = rows.filter((row) => matchesAllTerms([row.table_id, row.error ?? ''], term))
  return (
    <>
      {rows.length > 6 ? (
        <ListSearch
          count={rows.length}
          noun={{ one: 'table', other: 'tables' }}
          value={term}
          onChange={setTerm}
        />
      ) : null}
      {shown.length === 0 ? (
        <StateView state="empty" message="No table matches this search." />
      ) : null}
      {shown.map((row) => {
        const mark = rowMark(row.status)
        return (
          <ListRow
            key={row.table_id}
            interactive={false}
            title={row.table_id}
            mark={<StatusMark tone={mark.tone} label={mark.label} compact quiet />}
            note={row.error || undefined}
            noteTone="danger"
            meta={
              row.duration_ms
                ? `${formatNumber(row.duration_ms / 1000, { digits: 1, fixed: true })} s`
                : undefined
            }
          />
        )
      })}
    </>
  )
}

export function useCacheWarmup(api: ApiClient): {
  item: NoteItem | null
  menuItem: OverflowMenuItem
  dialog: ReactNode
} {
  const client = useMemo(() => cacheApi(api), [api])
  const queryClient = useQueryClient()
  const [logOpen, setLogOpen] = useState(false)
  const status = useQuery({
    queryKey: KEY,
    queryFn: client.status,
    refetchInterval: (query) => (warmupInProgress(query.state.data) ? 3000 : false),
  })
  const run = useMutation({
    mutationFn: client.run,
    meta: {
      success: (result) =>
        (result as { status?: string } | undefined)?.status === 'already_running'
          ? 'A cache warmup is already running.'
          : 'Cache warmup started.',
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
    onError: () => toast.error('Could not start the cache warmup. Try Re-warm all again.'),
  })
  const running = warmupInProgress(status.data) || run.isPending
  const failed = !!status.data && status.data.state === undefined && status.data.failed > 0
  const rows =
    status.data && status.data.state === undefined ? Object.values(status.data.rows ?? {}) : []

  let item: NoteItem | null = null
  if (status.isError) {
    item = {
      id: 'cache-error',
      tone: 'warn',
      title: 'Could not load the cache freshness.',
      action: { label: 'Try again', onClick: () => void status.refetch() },
    }
  } else if (failed && !running && status.data && status.data.state === undefined) {
    item = {
      id: 'cache-failed',
      tone: 'warn',
      title: `The cache warmup failed for ${pluralize(status.data.failed, 'table', 'tables')}.`,
      detail: 'Queries on those tables read straight from the source until the next warmup.',
      action: { label: 'Show log', onClick: () => setLogOpen(true) },
    }
  }

  const dialog = (
    <DialogShell
      open={logOpen}
      size="large"
      title="Cache freshness"
      body={warmupSummary(status.data)}
      onDismiss={() => setLogOpen(false)}
      actions={
        <>
          {!running && (
            <Button variant="secondary" onClick={() => run.mutate()}>
              Re-warm all
            </Button>
          )}
          <Button variant="invisible" onClick={() => setLogOpen(false)}>
            Close
          </Button>
        </>
      }
    >
      <LogRows rows={rows} />
      <p>
        Only the latest run is kept. Earlier runs are in the{' '}
        <AppLink href="/admin/activity">activity log</AppLink>.
      </p>
    </DialogShell>
  )

  return {
    item,
    menuItem: { label: 'Cache freshness…', onSelect: () => setLogOpen(true) },
    dialog,
  }
}
