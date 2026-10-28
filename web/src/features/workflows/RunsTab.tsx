import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  ActivityList,
  dateTime,
  FactList,
  Note,
  StateView,
  Timestamp,
  type ActivityItem,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { RUNS_KEY, RUNS_PAGE } from './keys'
import { RunDetail } from './RunDetail'
import { useNow } from './useNow'
import { useRuns } from './useRuns'
import { budgetText, modeLabel, runElapsed, scheduleNote, runMark, startedBy } from './runs'
import type { NextSchedule, WorkflowRun, WorkflowShow } from './types'

function scheduleValue(schedule: NextSchedule) {
  const note = scheduleNote(schedule)
  if (!schedule.next_at) return note ?? '—'
  return (
    <>
      <Timestamp value={schedule.next_at} />
      {note ? ` · ${note}` : ''}
    </>
  )
}
const COLUMNS = ['Run', 'Result', 'Started'] as const

export function RunsTab({
  api,
  show,
  isOwner,
}: {
  api: ApiClient
  show: WorkflowShow
  isOwner: boolean
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const router = useRouter()
  const raw = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const selected = typeof raw.run === 'string' && raw.run !== '' ? raw.run : null
  const setSelected = (runId: string | null) => {
    const { pathname, searchStr, hash } = router.state.location
    const params = new URLSearchParams(searchStr)
    if (runId) params.set('run', runId)
    else params.delete('run')
    const query = params.toString()
    void router.navigate({
      href: `${pathname}${query ? `?${query}` : ''}${hash ? `#${hash}` : ''}`,
      resetScroll: false,
    })
  }
  const runs = useRuns(client, id, true)
  const now = useNow()
  const [foreign, setForeign] = useState(false)
  const newestKey = (runs.data?.rows ?? []).map((run) => run.id).join(',')
  const [loaded, setLoaded] = useState<{ key: string; rows: WorkflowRun[]; more: boolean } | null>(
    null,
  )
  const older = loaded && loaded.key === newestKey ? loaded : null
  const loadOlder = useMutation({
    mutationFn: ({ before }: { before: string; key: string }) => client.runs(id, before),
    onSuccess: (page, { key }) => {
      setLoaded((current) => ({
        key,
        rows: [...(current && current.key === key ? current.rows : []), ...page],
        more: page.length >= RUNS_PAGE,
      }))
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  const start = useMutation({
    mutationFn: () => client.startTestRun(id),
    onSuccess: async (run) => {
      toast.success('Test run started')
      await queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
      setSelected(run.id)
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })

  const replay = useMutation({
    mutationFn: (runId: string) => client.startReplay(id, runId, show.active_activation_id),
    onSuccess: async (run) => {
      toast.success('Replay started as a test run')
      await queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
      setSelected(run.id)
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })

  if (selected) {
    return (
      <RunDetail
        api={api}
        show={show}
        runId={selected}
        isOwner={isOwner}
        onBack={() => {
          void queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
          setSelected(null)
        }}
        onOpen={(runId) => {
          setForeign(false)
          setSelected(runId)
        }}
        onForeign={() => {
          setForeign(true)
          setSelected(null)
        }}
      />
    )
  }

  if (runs.isError && isForbidden(runs.error)) {
    return <StateView state="blocked" message="Only an Editor of this workflow can see its runs." />
  }
  if (runs.isPending) return <StateView state="loading" message="Loading runs…" />
  if (runs.isError) return <StateView state="failed" message={workflowError(runs.error)} />

  const canStart = isOwner && show.active_version != null
  const newest = runs.data?.rows ?? []
  const schedule = runs.data?.schedule ?? null
  const known = new Set(newest.map((run) => run.id))
  const shown = [...newest, ...(older?.rows ?? []).filter((run) => !known.has(run.id))]
  const hasMore = older?.more ?? newest.length >= RUNS_PAGE
  const lastShown = shown[shown.length - 1]
  const items: ActivityItem[] = shown.map((run: WorkflowRun) => {
    const mark = runMark(run)
    return {
      id: run.id,
      tone: mark.tone,
      title: modeLabel(run),
      context: startedBy(run),
      detail: [runElapsed(run, now), budgetText(run.budget)].filter(Boolean).join(' · '),
      when: dateTime(run.started_at ?? run.created_at),
      outcome: mark.label,
      onOpen: () => setSelected(run.id),
      ...(canStart && show.active_activation_id
        ? {
            menu: [
              {
                label: 'Replay as test run',
                disabled: replay.isPending,
                onSelect: () => replay.mutate(run.id),
              },
            ],
            menuLabel: `More for ${modeLabel(run)}, ${startedBy(run)}`,
          }
        : {}),
    }
  })

  return (
    <SectionCard
      id="workflow-runs"
      title="Runs"
      description={`Live runs act with the owner’s authority. A test run reads for real and only pretends to write.${
        canStart ? ' A replay runs the active version over an earlier run’s input.' : ''
      }`}
      actions={
        canStart ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={start.isPending}
            onClick={() => start.mutate()}
          >
            {start.isPending ? 'Starting…' : 'Start test run'}
          </Button>
        ) : undefined
      }
    >
      {schedule && (
        <FactList
          layout="properties"
          label="Schedule"
          facts={[{ label: 'Next scheduled opportunity', value: scheduleValue(schedule) }]}
        />
      )}
      {foreign && (
        <Note tone="warn" heading="That run belongs to another workflow">
          Open it from that workflow.
        </Note>
      )}
      {items.length === 0 ? (
        <StateView
          state="empty"
          message={
            canStart
              ? 'This workflow has not run yet. Start a test run to see what it would do.'
              : 'This workflow has not run yet.'
          }
        />
      ) : (
        <ActivityList label="Runs" layout="table" columns={COLUMNS} items={items} />
      )}
      {items.length > 0 && hasMore && lastShown && (
        <div>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={loadOlder.isPending}
            onClick={() => loadOlder.mutate({ before: lastShown.id, key: newestKey })}
          >
            {loadOlder.isPending ? 'Loading…' : 'Load older runs'}
          </Button>
        </div>
      )}
    </SectionCard>
  )
}
