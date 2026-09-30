import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, IndexPage, Note, SectionTabs, SidePanel, StateView } from '../../patterns'
import { agentSchedulesApi } from '../../features/agent-schedules/api'
import {
  scheduleRowActions,
  SCHEDULE_COLUMNS,
  matchesFilter,
} from '../../features/agent-schedules/columns'
import {
  applyAgentSelection,
  applyShow,
  sortSchedules,
} from '../../features/agent-schedules/filters'
import { NeedsYou } from '../../features/agent-schedules/NeedsYou'
import { ScheduleFilterBar } from '../../features/agent-schedules/ScheduleFilterBar'
import type {
  AgentRun,
  ScheduleRow,
  ScheduleShowFilter,
  ScheduleSort,
} from '../../features/agent-schedules/types'

const QUERY_KEY = ['agent-schedules'] as const

const writeTarget = (kind: string, id: string) => kind + ':' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

export const Route = createFileRoute('/agents/schedules')({
  component: AgentSchedulesRoute,
})

function AgentSchedulesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => agentSchedulesApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()

  const [filter, setFilter] = useState('')
  const [show, setShow] = useState<ScheduleShowFilter>('all')
  const [agentSelection, setAgentSelection] = useState<readonly string[]>([])
  const [sort, setSort] = useState<ScheduleSort>('next_asc')
  const [deleting, setDeleting] = useState<ScheduleRow | null>(null)
  const [openRunsFor, setOpenRunsFor] = useState<ScheduleRow | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = useCallback((target: string) => {
    setWriting((current) => [...current, target])
  }, [])
  const endWrite = useCallback((target: string) => {
    setWriting((current) => without(current, target))
  }, [])

  const owner = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })

  useEffect(() => {
    if (owner.error) toast('Failed to load schedules: ' + owner.error.message, 'error')
  }, [owner.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const runs = useQuery({
    queryKey: ['agent-schedule-runs', openRunsFor?.id],
    queryFn: () =>
      openRunsFor && openRunsFor.agent_slug
        ? client.listRuns(openRunsFor.agent_slug, openRunsFor.id)
        : Promise.resolve({ data: [] as AgentRun[], has_more: false }),
    enabled: openRunsFor !== null,
  })

  const runNow = useMutation({
    onMutate: (s: ScheduleRow) => beginWrite(writeTarget('run', s.id)),
    onSettled: (_r, _e, s: ScheduleRow) => endWrite(writeTarget('run', s.id)),
    mutationFn: (s: ScheduleRow) => client.runNow(s.agent_slug as string, s.id),
    onSuccess: () => {
      toast('Run started', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Could not start run: ' + e.message, 'error'),
  })

  const togglePause = useMutation({
    onMutate: (s: ScheduleRow) => beginWrite(writeTarget('pause', s.id)),
    onSettled: (_r, _e, s: ScheduleRow) => endWrite(writeTarget('pause', s.id)),
    mutationFn: (s: ScheduleRow) =>
      client.update(s.agent_slug as string, s.id, { enabled: !s.enabled }),
    onSuccess: (_r, s: ScheduleRow) => {
      toast(s.enabled ? 'Schedule paused' : 'Schedule resumed', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Update failed: ' + e.message, 'error'),
  })

  const remove = useMutation({
    onMutate: (s: ScheduleRow) => beginWrite(writeTarget('delete', s.id)),
    onSettled: (_r, _e, s: ScheduleRow) => endWrite(writeTarget('delete', s.id)),
    mutationFn: (s: ScheduleRow) => client.remove(s.agent_slug as string, s.id),
    onSuccess: (_r, s: ScheduleRow) => {
      toast('Schedule deleted', 'success')
      setDeleting((current) => (current?.id === s.id ? null : current))
      return invalidate()
    },
    onError: (e: Error) => toast('Delete failed: ' + e.message, 'error'),
  })

  const acknowledge = useMutation({
    mutationFn: (scheduleId?: string) => client.acknowledgeAttention(scheduleId),
    onSuccess: () => invalidate(),
    onError: (e: Error) => toast('Could not dismiss: ' + e.message, 'error'),
  })

  const all = owner.data?.data ?? []
  const filtered = applyAgentSelection(applyShow(all, show), agentSelection)
  const rows = sortSchedules(filtered, sort)

  const closeConfirm = useCallback(() => setDeleting(null), [])
  const closeRuns = useCallback(() => setOpenRunsFor(null), [])
  const deletingThisSchedule =
    deleting !== null && writing.includes(writeTarget('delete', deleting.id))

  const lapsed = owner.data?.lapsed_connections ?? []

  return (
    <IndexPage
      header={{ eyebrow: 'Agents', title: 'Schedules' }}
      tabs={
        <SectionTabs
          items={[
            { label: 'Agents', href: '/agents', active: false },
            { label: 'Schedules', href: '/agents/schedules', active: true },
          ]}
        />
      }
      notice={
        <>
          {lapsed[0] ? (
            <Note
              tone="warn"
              action={{
                label: 'Reconnect',
                href: lapsed.length === 1 ? lapsed[0].href : '/me/connections',
                variant: 'primary',
              }}
            >
              {lapsed.length === 1
                ? `The connection to ${lapsed[0].name} has expired, so schedules using it cannot run.`
                : `${lapsed.length} connections have expired, so schedules using them cannot run.`}
            </Note>
          ) : null}
          {owner.data && !owner.data.runs_available ? (
            <StateView
              state="blocked"
              message="This deployment doesn't keep a record of what each run did. Your schedules still run on time, and you can still pause them here — only the history is missing. Ask an admin about turning run history on."
            />
          ) : null}
        </>
      }
      intro={
        <NeedsYou
          schedules={all}
          isAdmin={bootstrap.user.is_admin}
          onDismiss={(s) => acknowledge.mutate(s.id)}
          onDismissAll={() => acknowledge.mutate(undefined)}
          onRetry={(s) => runNow.mutate(s)}
          onOpenRuns={(s) => setOpenRunsFor(s)}
        />
      }
      query={{
        data: rows,
        isPending: owner.isPending,
        isError: owner.isError,
        error: owner.error,
      }}
      search={{
        label: 'Search schedules',
        placeholder: 'Search by name, agent or prompt…',
        value: filter,
        onChange: setFilter,
        matches: matchesFilter,
      }}
      filter={
        <ScheduleFilterBar
          schedules={all}
          show={show}
          onShowChange={setShow}
          agentSelection={agentSelection}
          onAgentSelectionChange={setAgentSelection}
          sort={sort}
          onSortChange={setSort}
        />
      }
      body={{
        columns: SCHEDULE_COLUMNS,
        rowKey: (s) => s.id,
        rowActions: (s) =>
          scheduleRowActions(
            s,
            (row) => runNow.mutate(row),
            (row) => togglePause.mutate(row),
            (row) => setDeleting(row),
            writing,
          ),
        pinnedActions: true,
        onRowActivate: owner.data?.runs_available ? (s) => setOpenRunsFor(s) : undefined,
        messages: {
          loading: 'Loading schedules…',
          empty: (
            <>
              <div className="big">No schedules yet</div>
              <div>
                <a href="/agents?new=1">Create an agent</a> and give it a schedule.
              </div>
            </>
          ),
          nothingFound: `No schedules match "${filter}"`,
          failed: owner.error ? 'Failed to load: ' + owner.error.message : undefined,
        },
      }}
    >
      <SidePanel
        open={openRunsFor !== null}
        onOpenChange={(open) => !open && closeRuns()}
        title={openRunsFor?.name ?? ''}
        subtitle={openRunsFor?.prompt ?? undefined}
      >
        {runs.isPending ? <div>Loading…</div> : null}
        {runs.isError ? <div>Failed to load run history.</div> : null}
        <ul className="act-runs-list">
          {(runs.data?.data ?? []).map((r) => (
            <li key={r.id}>
              <span className={'status-pill status-' + r.status}>{r.status}</span>
              {r.started_at ? <time dateTime={r.started_at}>{r.started_at}</time> : null}
            </li>
          ))}
        </ul>
      </SidePanel>
      <ConfirmAction
        open={deleting !== null}
        title="Delete schedule?"
        body={deleting ? `Remove "${deleting.name}"? This cannot be undone.` : undefined}
        confirmLabel="Delete"
        busy={deletingThisSchedule}
        onCancel={closeConfirm}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
