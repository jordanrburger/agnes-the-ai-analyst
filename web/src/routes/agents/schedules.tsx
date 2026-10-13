import { createFileRoute, useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, IndexPage, Note, SectionTabs, SidePanel, StateView } from '../../patterns'
import { agentSchedulesApi } from '../../features/agent-schedules/api'
import {
  scheduleRowActions,
  SCHEDULE_COLUMNS,
  searchText,
} from '../../features/agent-schedules/columns'
import {
  applyAgentSelection,
  applyShow,
  parseShow,
  sortSchedules,
} from '../../features/agent-schedules/filters'
import { NoMatchingSchedules } from '../../features/agent-schedules/NoMatchingSchedules'
import { NeedsYou } from '../../features/agent-schedules/NeedsYou'
import { followRun, loadScheduleRuns, runOutcomeMessage } from '../../features/agent-schedules/runs'
import { RunList } from '../../features/agent-schedules/RunList'
import { ScheduleFilterBar } from '../../features/agent-schedules/ScheduleFilterBar'
import type {
  AgentRun,
  ScheduleRow,
  ScheduleShowFilter,
  ScheduleSort,
} from '../../features/agent-schedules/types'

const QUERY_KEY = ['agent-schedules'] as const
const runsKey = (scheduleId: string | undefined, attention?: readonly string[]) =>
  attention
    ? (['agent-schedule-runs', scheduleId, attention.join(',')] as const)
    : (['agent-schedule-runs', scheduleId] as const)
const HASH_PREFIX = 'schedule-'
const FOLLOW = { firstDelayMs: 2000, delayMs: 3000, maxTries: 200 }

const writeTarget = (kind: string, id: string) => kind + ':' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

type SchedulesSearch = { show?: ScheduleShowFilter }

function validateSearch(raw: Record<string, unknown>): SchedulesSearch {
  const show = parseShow(raw.show)
  return show ? { show } : {}
}

export const Route = createFileRoute('/agents/schedules')({
  validateSearch,
  component: AgentSchedulesRoute,
})

function AgentSchedulesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => agentSchedulesApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()

  const [filter, setFilter] = useState('')
  const navigate = Route.useNavigate()
  const requestedShow = validateSearch(Route.useSearch()).show ?? 'all'
  const hash = useRouterState({ select: (state) => state.location.hash })
  const [agentSelection, setAgentSelection] = useState<readonly string[]>([])
  const [sort, setSort] = useState<ScheduleSort>('next_asc')
  const [deleting, setDeleting] = useState<ScheduleRow | null>(null)
  const [openRunsId, setOpenRunsId] = useState<string | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = useCallback((target: string) => {
    setWriting((current) => [...current, target])
  }, [])
  const endWrite = useCallback((target: string) => {
    setWriting((current) => without(current, target))
  }, [])

  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const owner = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })
  const openRunsFor = owner.data?.data.find((s) => s.id === openRunsId) ?? null

  useEffect(() => {
    if (owner.error) toast('Failed to load schedules: ' + owner.error.message, 'error')
  }, [owner.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const runs = useQuery({
    queryKey: runsKey(openRunsFor?.id, openRunsFor?.attention_run_ids),
    queryFn: () =>
      openRunsFor
        ? loadScheduleRuns(client, openRunsFor)
        : Promise.resolve({ older: [] as AgentRun[], recent: [] as AgentRun[] }),
    enabled: openRunsFor !== null,
  })

  const followOutcome = (s: ScheduleRow, runId: string) => {
    const slug = s.agent_slug
    if (!slug) return
    void followRun(() => client.getRun(slug, runId), {
      ...FOLLOW,
      isCancelled: () => !alive.current,
    }).then((run) => {
      if (!run || !alive.current) return
      const outcome = runOutcomeMessage(s.name, run)
      toast(outcome.text, outcome.kind)
      void invalidate()
      void queryClient.invalidateQueries({ queryKey: runsKey(s.id) })
    })
  }

  const runNow = useMutation({
    onMutate: (s: ScheduleRow) => beginWrite(writeTarget('run', s.id)),
    onSettled: (_r, _e, s: ScheduleRow) => endWrite(writeTarget('run', s.id)),
    mutationFn: (s: ScheduleRow) => client.runNow(s.agent_slug as string, s.id),
    onSuccess: (result, s: ScheduleRow) => {
      toast('Run started', 'success')
      if (result.run_id) followOutcome(s, result.run_id)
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
  const runsAvailable = owner.data?.runs_available ?? false
  const show: ScheduleShowFilter =
    owner.data && applyShow(all, requestedShow).length === 0 ? 'all' : requestedShow
  const setShow = (next: ScheduleShowFilter) =>
    void navigate({
      resetScroll: false,
      search: next === 'all' ? {} : { show: next },
      replace: true,
    })
  const filtered = applyAgentSelection(applyShow(all, show), agentSelection)

  const openedHash = useRef<string | null>(null)
  useEffect(() => {
    if (!owner.data || openedHash.current === hash) return
    openedHash.current = hash
    if (!owner.data.runs_available || !hash.startsWith(HASH_PREFIX)) return
    const target = owner.data.data.find((s) => s.id === hash.slice(HASH_PREFIX.length))
    if (target) setOpenRunsId(target.id)
  }, [owner.data, hash])
  const rows = sortSchedules(filtered, sort)

  const closeConfirm = useCallback(() => setDeleting(null), [])
  const closeRuns = useCallback(() => setOpenRunsId(null), [])
  const deletingThisSchedule =
    deleting !== null && writing.includes(writeTarget('delete', deleting.id))

  const lapsed = owner.data?.lapsed_connections ?? []
  const retryOpen =
    openRunsFor?.agent_slug && runsAvailable ? () => runNow.mutate(openRunsFor) : undefined
  const filtersHideAll = all.length > 0 && filtered.length === 0
  const clearFilters = () => {
    setAgentSelection([])
    setShow('all')
  }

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
              }}
            >
              {lapsed.length === 1
                ? `The connection to ${lapsed[0].name} has expired, so schedules using it cannot run.`
                : `${lapsed.length} connections have expired, so schedules using them cannot run.`}
            </Note>
          ) : null}
          {owner.data && !owner.data.runs_available && all.length > 0 ? (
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
          onOpenRuns={(s) => setOpenRunsId(s.id)}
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
        searchText,
      }}
      filter={
        all.length === 0 ? null : (
          <ScheduleFilterBar
            schedules={all}
            show={show}
            onShowChange={setShow}
            agentSelection={agentSelection}
            onAgentSelectionChange={setAgentSelection}
            sort={sort}
            onSortChange={setSort}
          />
        )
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
            runsAvailable,
          ),
        pinnedActions: true,
        onRowActivate: runsAvailable ? (s) => setOpenRunsId(s.id) : undefined,
        messages: {
          loading: 'Loading schedules…',
          empty: filtersHideAll ? (
            <NoMatchingSchedules onClear={clearFilters} />
          ) : (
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
        {runs.isPending ? <StateView state="loading" message="Loading run history…" /> : null}
        {runs.isError ? <div>Failed to load run history.</div> : null}
        {runs.data && runs.data.older.length > 0 ? (
          <>
            <div className="tw:text-sm tw:font-medium tw:text-muted-foreground">
              {runs.data.older.length === 1
                ? 'Still asking for you — older than the runs below'
                : `${runs.data.older.length} still asking for you — older than the runs below`}
            </div>
            <RunList runs={runs.data.older} isAdmin={bootstrap.user.is_admin} onRetry={retryOpen} />
            <div className="tw:text-sm tw:font-medium tw:text-muted-foreground">Recent</div>
          </>
        ) : null}
        <RunList
          runs={runs.data?.recent ?? []}
          isAdmin={bootstrap.user.is_admin}
          onRetry={retryOpen}
        />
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
