import { useMemo, useState } from 'react'
import { runReadingOn } from '../../patterns/runReading'
import { Button } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import {
  ConfirmAction,
  StateView,
  type FacetSelection,
  type OverflowMenuItem,
} from '../../patterns'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentRun, AgentsListApi } from '../agents-list/api'
import { builderHref, isRecipient, type AgentIndexRow } from '../agents-list/model'
import { SectionHead, sortSchedules } from '../agents-list/agentParts'
import { isFailed } from '../agents-list/RunDrawer'
import { stopFailure, type RunStopping } from '../agents-list/runStop'
import { RunDetail } from './RunDetail'
import { RunsIndex } from './RunsIndex'
import { runFacets, runMoment, type IndexRun } from './runIndex'
import { SchedulesList } from './SchedulesList'
import { humanError } from '../../api/errorMessages'

const RUNS_KEY = 'conversation-runs'

export function useRunHistory(client: AgentsListApi, slug: string, recipient: boolean) {
  return useInfiniteQuery({
    queryKey: [RUNS_KEY, slug, recipient ? 'mine' : 'schedule'],
    queryFn: ({ pageParam }) =>
      client.runs(
        slug,
        pageParam,
        recipient ? { limit: 25, mine: true } : { limit: 25, triggerKind: 'schedule' },
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
    enabled: Boolean(slug),
    retry: false,
  })
}

export function recipientScheduleWords(agent: AgentIndexRow): string {
  const owner = agent.ownership.owner_name || 'Its owner'
  const first = owner.split(' ')[0] || owner
  return agent.counts.schedules > 0
    ? `${owner}’s schedule runs for ${first} only. Duplicate it to schedule your own.`
    : 'It runs when you ask. Duplicate it to put it on a schedule.'
}

export function RunsTab({
  agent,
  slug,
  schedules,
  schedulesLoading,
  client,
  runStop,
  scheduleClient,
  onSchedulesChanged,
  selectedId,
  onSelect,
  detailId,
  onDetail,
  onClearSelected,
  onDuplicate,
  duplicating = false,
}: {
  agent: AgentIndexRow
  slug: string
  schedules: ScheduleRow[]
  schedulesLoading: boolean
  client: AgentsListApi
  runStop: RunStopping
  scheduleClient: AgentSchedulesApi
  onSchedulesChanged: () => void
  selectedId: string | null
  onSelect: (run: Pick<AgentRun, 'id'>) => void
  detailId: string | null
  onDetail: (id: string | null) => void
  onClearSelected?: () => void
  onDuplicate?: () => void
  duplicating?: boolean
}) {
  const [selection, setSelection] = useState<FacetSelection>({})
  const [stopping, setStopping] = useState<string | null>(null)
  const [removing, setRemoving] = useState<ScheduleRow | null>(null)
  const queryClient = useQueryClient()
  const recipient = isRecipient(agent)
  const owner = agent.ownership.owner_name || 'its owner'

  const history = useRunHistory(client, slug, recipient)
  const runs = (history.data?.pages.flatMap((p) => p.data) ?? []) as IndexRun[]
  const detailRun = useQuery({
    queryKey: ['conversation-run', slug, detailId],
    queryFn: () => client.run(slug, detailId!),
    enabled: Boolean(slug) && Boolean(detailId),
    initialData: () => runs.find((r) => r.id === detailId),
    retry: false,
  })
  const reading = runReadingOn()
  const factsId = reading && !recipient && !detailId ? selectedId : null
  const factsRun = useQuery({
    queryKey: ['conversation-run', slug, factsId],
    queryFn: () => client.run(slug, factsId!),
    enabled: Boolean(slug) && Boolean(factsId),
    initialData: () => runs.find((r) => r.id === factsId),
    retry: false,
  })
  const runNow = useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.runNow(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Started “${s.name}”. It shows up under runs as it goes.`, 'success')
      onSchedulesChanged()
      void queryClient.invalidateQueries({ queryKey: [RUNS_KEY, slug] })
    },
    onError: (e: Error, s) =>
      toast(
        e instanceof ApiError && e.status === 409
          ? `“${s.name}” is already running.`
          : 'Could not start the run: ' + humanError(e),
        e instanceof ApiError && e.status === 409 ? 'warning' : 'error',
      ),
  })

  const stop = useMutation({
    mutationFn: (runId: string) => client.stopRun(runId),
    onSuccess: () => {
      toast('Stopping the run. It ends at its next safe point.', 'success')
      onSchedulesChanged()
      void queryClient.invalidateQueries({ queryKey: [RUNS_KEY, slug] })
      void queryClient.invalidateQueries({ queryKey: ['conversation-run', slug] })
    },
    onError: (e: Error) => {
      const failure = stopFailure(e)
      toast(failure.text, failure.kind)
      if (!failure.finished) return
      onSchedulesChanged()
      void queryClient.invalidateQueries({ queryKey: [RUNS_KEY, slug] })
      void queryClient.invalidateQueries({ queryKey: ['conversation-run', slug] })
    },
  })
  const toggle = useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.update(slug, s.id, { enabled: !s.enabled }),
    onSuccess: (_, s) => {
      toast(s.enabled ? `Paused “${s.name}”.` : `Resumed “${s.name}”.`, 'success')
      onSchedulesChanged()
    },
    onError: (e: Error) => toast('Could not change the schedule: ' + humanError(e), 'error'),
  })
  const remove = useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.remove(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Deleted “${s.name}”.`, 'success')
      onSchedulesChanged()
    },
    onError: (e: Error) => toast('Could not delete the schedule: ' + humanError(e), 'error'),
  })
  const canManage = !recipient && agent.editable && !agent.is_default
  const schedulesHref = `${builderHref(agent)}&section=schedules`
  const scheduleMenu = (s: ScheduleRow): OverflowMenuItem[] =>
    canManage
      ? [
          { label: 'Edit…', href: `${schedulesHref}&schedule=${encodeURIComponent(s.id)}` },
          { label: s.enabled ? 'Pause' : 'Resume', onSelect: () => toggle.mutate(s) },
          { label: 'Delete…', danger: true, onSelect: () => setRemoving(s) },
        ]
      : []
  const confirmRemove = (
    <ConfirmAction
      open={removing !== null}
      title={removing ? `Delete “${removing.name}”?` : 'Delete this schedule?'}
      body="It stops running. Past runs stay in the history."
      confirmLabel="Delete schedule"
      busy={remove.isPending}
      onCancel={() => setRemoving(null)}
      onConfirm={() => {
        if (removing) remove.mutate(removing)
        setRemoving(null)
      }}
    />
  )
  const confirmStop = (
    <ConfirmAction
      open={stopping !== null}
      title="Stop this run?"
      body="It ends at its next safe point."
      confirmLabel="Stop run"
      busy={stop.isPending}
      onCancel={() => setStopping(null)}
      onConfirm={() => {
        if (stopping) stop.mutate(stopping)
        setStopping(null)
      }}
    />
  )

  const scheduleOf = (r: AgentRun) => schedules.find((s) => s.id === r.trigger_ref)
  const multi = schedules.length > 1
  const facets = useMemo(
    () =>
      runFacets(
        schedules.map((s) => s.name),
        (r) => schedules.find((s) => s.id === r.trigger_ref)?.name,
      ),
    [schedules],
  )

  const detail = detailId
    ? (() => {
        const run = detailRun.data
        if (!run)
          return (
            <div className="agent-panel-run">
              {detailRun.isError ? (
                <StateView state="failed" message="That run could not be loaded." />
              ) : (
                <StateView state="loading" message="Loading run…" />
              )}
            </div>
          )
        return (
          <RunDetail
            run={run}
            schedule={scheduleOf(run)}
            owner={owner}
            slug={slug}
            client={client}
            onBack={() => onDetail(null)}
            onRunAgain={recipient ? null : (s) => runNow.mutate(s)}
            onStop={recipient || !runStop.enabled ? null : setStopping}
          />
        )
      })()
    : null

  const failures = (s: ScheduleRow) => {
    let count = 0
    for (const r of runs
      .filter((r) => r.trigger_ref === s.id)
      .sort((a, b) => Date.parse(runMoment(b) ?? '') - Date.parse(runMoment(a) ?? ''))) {
      if (!isFailed(r.status)) break
      count += 1
    }
    return Math.max(count, 1)
  }
  const factsPanel =
    factsId && factsRun.data ? (
      <RunDetail
        key={factsRun.data.id}
        run={factsRun.data}
        schedule={scheduleOf(factsRun.data)}
        owner={owner}
        slug={slug}
        client={client}
        onBack={() => onClearSelected?.()}
        onRunAgain={(s) => runNow.mutate(s)}
        onStop={runStop.enabled ? setStopping : null}
        facts
      />
    ) : undefined
  const historyIndex = (
    <RunsIndex
      runs={runs}
      facets={facets}
      selection={selection}
      onSelection={setSelection}
      scheduleNameOf={(r) => (multi ? scheduleOf(r)?.name : undefined)}
      selectedId={recipient ? detailId : selectedId}
      selectedPanel={recipient || !reading ? undefined : (factsPanel ?? null)}
      onSelect={
        recipient
          ? (r) => onDetail(r.id)
          : (r) =>
              reading && r.id === selectedId && onClearSelected ? onClearSelected() : onSelect(r)
      }
      hasMore={Boolean(history.hasNextPage)}
      fetchingMore={history.isFetchingNextPage}
      onMore={() => void history.fetchNextPage()}
      state={history.isPending ? 'loading' : history.isError ? 'error' : 'ready'}
    />
  )
  if (recipient) {
    return (
      <>
        {detail}
        {confirmStop}
        <div className="agent-panel-runs" hidden={Boolean(detailId)}>
          <div className="agent-panel-runs__copy">
            <p className="agent-panel__quiet">{recipientScheduleWords(agent)}</p>
            {onDuplicate ? (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={duplicating}
                onClick={onDuplicate}
              >
                {duplicating ? 'Duplicating…' : 'Duplicate'}
              </Button>
            ) : null}
          </div>
          {history.isPending || history.isError || runs.length > 0 ? (
            <section aria-label="Your runs">
              <SectionHead label="Your runs" />
              {historyIndex}
            </section>
          ) : null}
        </div>
      </>
    )
  }
  return (
    <>
      {detail}
      {confirmStop}
      {confirmRemove}
      <div className="agent-panel-runs" hidden={Boolean(detailId)}>
        <section aria-label="Schedules">
          <SectionHead
            label="Schedules"
            actions={
              canManage ? [{ label: 'Add schedule', href: `${schedulesHref}&new_schedule=1` }] : []
            }
          />
          {schedulesLoading && schedules.length === 0 ? (
            <StateView state="loading" message="Loading schedules…" />
          ) : schedules.length === 0 ? (
            <StateView state="empty" message="No schedules yet." />
          ) : (
            <SchedulesList
              schedules={sortSchedules(schedules)}
              canRun={(s) =>
                s.enabled && s.last_run?.status !== 'running' && s.last_run?.status !== 'queued'
              }
              runPending={(s) => runNow.isPending && runNow.variables?.id === s.id}
              onRun={(s) => runNow.mutate(s)}
              onStop={runStop.enabled ? setStopping : undefined}
              stopOff={runStop.offText}
              onAnswer={(id) => onSelect({ id })}
              onDetails={onDetail}
              failures={failures}
              menuFor={scheduleMenu}
            />
          )}
        </section>
        <section aria-label="Recent runs">
          <SectionHead label="Recent runs" />
          {historyIndex}
        </section>
      </div>
    </>
  )
}
