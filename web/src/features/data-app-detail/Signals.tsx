import { useMemo } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Switch } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { AppLink, Note, StateView, Timestamp } from '../../patterns'
import { chatHref } from '../../patterns/PromptList'
import { pluralize } from '../../patterns/pluralize'
import { SettingRow } from '../../patterns/SettingRow'
import { toast } from '../../patterns/toast'
import { agentAccessNeedsPostgres, agentViewsSwitchedOff, dataAppDetailApi } from './api'
import { SIGNALS_QUERY_KEY } from './keys'

export function SignalsBlock({
  api,
  slug,
  appName,
  canManage,
  canChat,
}: {
  api: ApiClient
  slug: string
  appName: string
  canManage: boolean
  canChat: boolean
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
    onError: (error) =>
      toast.error(`Couldn't change this setting. ${humanError(error)} Try again.`),
  })
  const refresh = useMutation({
    meta: { errorShownInline: true },
    mutationFn: () => client.refreshSignals(slug),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key })
      toast('Signals are up to date.', 'success')
    },
    onError: (error) =>
      toast.error(`Couldn't ask the app for its signals. ${humanError(error)} Try again.`),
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
    const prompt = `Add signals to my app ${appName} (${slug}). A signal is something the app finds that needs a person, such as a failed check or a payment waiting for approval. List the kinds of signal under "signals" in agnes-config/views.json, then make the app report the open ones: from a scheduled job in agnes-config/jobs.json that calls PUT /api/data-apps/${slug}/signals with the job's own token, so it works while the app sleeps. Read the documentation page about signals first, then deploy.`
    return (
      <div className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:text-sm">
          Signals are things an app finds that need a person, such as a failed check or a payment
          waiting for approval. Each one shows up in your Inbox and under Needs you on Home until
          the app stops reporting it.
        </p>
        <p className="tw:text-sm tw:text-muted-foreground">
          This app doesn’t report any yet. Its builder lists the kinds of signal under signals in
          agnes-config/views.json and has the app report what is open, for example from a job that
          runs on a schedule, so it works while the app sleeps.
        </p>
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
          {canManage && canChat && (
            <Button asChild variant="secondary" size="small">
              <AppLink href={chatHref(prompt)}>Add signals in chat</AppLink>
            </Button>
          )}
          <AppLink href="/documentation/data-apps#putting-what-needs-a-person-on-home">
            How signals work
          </AppLink>
        </div>
      </div>
    )
  }
  const following = new Set(data.following)
  const open = (kind: string) => data.signals.filter((s) => s.kind === kind).length
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:text-sm tw:text-muted-foreground">
        {data.last_reported_at ? (
          <>
            Last reported <Timestamp value={data.last_reported_at} />
            {data.last_reported_via === 'refresh' ? ' (asked for by Refresh)' : ''}. A sleeping app
            reports only when its job runs or you refresh.
          </>
        ) : (
          'This app has not reported yet. A sleeping app reports only when its job runs or you refresh.'
        )}
      </p>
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
