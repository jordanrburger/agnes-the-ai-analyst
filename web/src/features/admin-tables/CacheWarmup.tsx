import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink } from '../../patterns/AppLink'
import { DialogShell } from '../../patterns/DialogShell'
import { ListRow } from '../../patterns/ListRow'
import { ListSearch } from '../../patterns/LongList'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { Note } from '../../patterns/Note'
import { StateView } from '../../patterns/StateView'
import { StatusMark } from '../../patterns/StatusMark'
import type { StatusTone } from '../../patterns/statusWords'
import { toast } from '../../patterns/toast'
import { cacheApi, warmupInProgress, type WarmupRow, type WarmupState } from './cacheApi'
import { plural } from './model'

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
  return `Last run: ${state.completed} ok, ${plural(state.failed, 'error', 'errors')}`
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
            meta={row.duration_ms ? `${(row.duration_ms / 1000).toFixed(1)} s` : undefined}
          />
        )
      })}
    </>
  )
}

export function CacheWarmup({ api }: { api: ApiClient }) {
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
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
    onError: () => toast.error('Could not start the cache warmup. Try Re-warm all again.'),
  })
  const running = warmupInProgress(status.data) || run.isPending
  const failed = !!status.data && status.data.state === undefined && status.data.failed > 0
  const rows =
    status.data && status.data.state === undefined ? Object.values(status.data.rows ?? {}) : []

  if (status.isPending) return null
  if (status.isError)
    return (
      <Note tone="warn" actions={[{ label: 'Try again', onClick: () => void status.refetch() }]}>
        Could not load the cache freshness. Try again.
      </Note>
    )
  return (
    <>
      <Note
        tone={failed && !running ? 'warn' : 'neutral'}
        heading="Cache freshness"
        actions={[
          ...(running ? [] : [{ label: 'Re-warm all', onClick: () => run.mutate() }]),
          { label: 'Show log', onClick: () => setLogOpen(true) },
        ]}
      >
        {warmupSummary(status.data)}
      </Note>
      <DialogShell
        open={logOpen}
        size="large"
        title="Cache warmup log"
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
    </>
  )
}
