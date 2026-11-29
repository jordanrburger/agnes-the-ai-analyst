import { useMemo, useState } from 'react'
import { Button } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import {
  ConfirmAction,
  LoadFailed,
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
import { useScheduleActions } from '../agent-schedules/useScheduleActions'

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
  const factsId = !recipient && !detailId ? selectedId : null
  const factsRun = useQuery({
    queryKey: ['conversation-run', slug, factsId],
    queryFn: () => client.run(slug, factsId!),
    enabled: Boolean(slug) && Boolean(factsId),
    initialData: () => runs.find((r) => r.id === factsId),
    retry: false,
  })
  const schedule = useScheduleActions({
    slug,
    client: scheduleClient,
    onChanged: onSchedulesChanged,
    onStarted: () => void queryClient.invalidateQueries({ queryKey: [RUNS_KEY, slug] }),
  })
  const runNow = schedule.runNow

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
  const canManage = !recipient && agent.editable
  const canEdit = canManage && !agent.is_default
  const schedulesHref = `${builderHref(agent)}&section=schedules`
  const scheduleMenu = (s: ScheduleRow): OverflowMenuItem[] =>
    canManage
      ? [
          ...(canEdit
            ? [{ label: 'Edit…', href: `${schedulesHref}&schedule=${encodeURIComponent(s.id)}` }]
            : []),
          ...schedule.menu(s),
        ]
      : []
  const confirmRemove = schedule.confirmRemove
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
                <LoadFailed what="this run" query={detailRun} />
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
      selectedPanel={recipient ? undefined : (factsPanel ?? null)}
      onSelect={
        recipient
          ? (r) => onDetail(r.id)
          : (r) => (r.id === selectedId && onClearSelected ? onClearSelected() : onSelect(r))
      }
      hasMore={Boolean(history.hasNextPage)}
      fetchingMore={history.isFetchingNextPage}
      onMore={() => void history.fetchNextPage()}
      state={history.isPending ? 'loading' : 'ready'}
      failed={history.isError && !history.isFetchNextPageError ? history : undefined}
      failedMore={
        history.isFetchNextPageError
          ? { error: history.error, refetch: () => history.fetchNextPage() }
          : undefined
      }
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
              canEdit ? [{ label: 'Add schedule', href: `${schedulesHref}&new_schedule=1` }] : []
            }
          />
          {schedulesLoading && schedules.length === 0 ? (
            <StateView state="loading" message="Loading schedules…" />
          ) : schedules.length === 0 ? (
            <StateView state="empty" message="No schedules yet." />
          ) : (
            <SchedulesList
              schedules={sortSchedules(schedules)}
              canRun={(s) => s.enabled && schedule.canRun(s)}
              runPending={schedule.runPending}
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
