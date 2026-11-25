import { useMemo } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Switch } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { Note, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { SettingRow } from '../../patterns/SettingRow'
import { toast } from '../../patterns/toast'
import { agentAccessNeedsPostgres, agentViewsSwitchedOff, dataAppDetailApi } from './api'
import { SIGNALS_QUERY_KEY } from './keys'

export function SignalsBlock({
  api,
  slug,
  canManage,
}: {
  api: ApiClient
  slug: string
  canManage: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const key = SIGNALS_QUERY_KEY(slug)
  const query = useQuery({ queryKey: key, queryFn: () => client.signals(slug), retry: false })
  const follow = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (kinds: string[]) => client.setSignalsFollow(slug, kinds),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data)
      toast('Your signals are updated.', 'success')
    },
    onError: (error) => toast.error(`Couldn't change this setting. ${humanError(error)} Try again.`),
  })
  const refresh = useMutation({
    meta: { errorShownInline: true },
    mutationFn: () => client.refreshSignals(slug),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key })
      toast('Signals are up to date.', 'success')
    },
    onError: (error) => toast.error(`Couldn't ask the app for its signals. ${humanError(error)} Try again.`),
  })
  if (agentViewsSwitchedOff(query.error) || agentAccessNeedsPostgres(query.error)) return null
  if (query.isPending) return <StateView state="loading" message="Loading signals…" />
  if (query.isError || !query.data) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-2">
        <Note tone="warn">{humanError(query.error)}</Note>
        <div>
          <Button type="button" variant="secondary" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </div>
      </div>
    )
  }
  const data = query.data
  if (!data.declared) {
    return (
      <StateView
        state="empty"
        message="This app has not listed any kinds of signal. Its builder lists them under signals in agnes-config/views.json."
      />
    )
  }
  const following = new Set(data.following)
  const open = (kind: string) => data.signals.filter((s) => s.kind === kind).length
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {canManage && data.source && (
        <div>
          <Button
            type="button"
            variant="secondary"
            disabled={refresh.isPending}
            onClick={() => refresh.mutate()}
          >
            Refresh
          </Button>
        </div>
      )}
      {data.kinds.map((kind) => (
        <SettingRow
          key={kind.kind}
          label={kind.label}
          description={[kind.description, `${pluralize(open(kind.kind), 'open signal')}`]
            .filter(Boolean)
            .join(' · ')}
          control={({ controlId, descriptionId }) => (
            <Switch
              id={controlId}
              aria-describedby={descriptionId}
              checked={following.has(kind.kind)}
              disabled={follow.isPending}
              onCheckedChange={(next) => {
                const kinds = new Set(following)
                if (next) kinds.add(kind.kind)
                else kinds.delete(kind.kind)
                follow.mutate([...kinds])
              }}
            />
          )}
        />
      ))}
    </div>
  )
}
