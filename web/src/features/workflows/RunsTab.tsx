import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { loadFailureReason } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  ActivityList,
  DateRangeFilter,
  dateTime,
  sinceWord,
  FactList,
  FactStrip,
  InfoTip,
  LoadFailed,
  NothingFound,
  Note,
  StateView,
  Timestamp,
  type ActivityItem,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { RUNS_KEY, RUNS_PAGE } from './keys'
import { workflowRunHref } from './paths'
import { RunsFilterBar } from './RunsFilterBar'
import { RunDetail } from './RunDetail'
import { shortRunId } from './RunStrip'
import { useNow } from './useNow'
import { useRuns, useRunsSummary } from './useRuns'
import { useStartForm } from './useStartForm'
import { useVersionTest } from './useVersionTest'
import { useWaiting } from './useWaiting'
import {
  defaultRange,
  filterKey,
  dayKey,
  MAX_RANGE_DAYS,
  rangeTooLong,
  isDefault,
  parseFilters,
  runQuery,
  searchParams,
  type RunFilters,
} from './runsFilter'
import {
  finishedCost,
  foldRuns,
  isOpen,
  modeLabel,
  runElapsed,
  runRowNote,
  scheduleNote,
  runMark,
  startedBy,
  summaryFacts,
  versionOf,
} from './runs'
import type { NextSchedule, WorkflowRun, WorkflowShow } from './types'
import { useBrand } from '../../brand'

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
const RANGE_PRESETS = [
  { label: 'Last 7 days', days: 6 },
  { label: 'Last 30 days', days: 29 },
  { label: 'Last 90 days', days: 89 },
]
const FILTER_KEYS = ['mode', 'status', 'since', 'until']

export function RunsTab({
  api,
  show,
  isOwner,
  canStartRuns,
}: {
  api: ApiClient
  show: WorkflowShow
  isOwner: boolean
  canStartRuns: boolean
}) {
  const brand = useBrand()
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const router = useRouter()
  const raw = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const onRunPage = show.deputy_view === true
  const selected = onRunPage && typeof raw.run === 'string' && raw.run !== '' ? raw.run : null
  const setSelected = (runId: string | null) => {
    if (runId && !onRunPage) {
      void router.navigate({ href: workflowRunHref(id, runId, show.instance) })
      return
    }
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
  const openRun = (runId: string) => setSelected(runId)
  const now = useNow()
  const day = dayKey(now)
  const filters = useMemo(() => parseFilters(raw, day), [raw, day])
  const query = useMemo(() => runQuery(filters), [filters])
  const queryId = filterKey(query)
  const tooLong = rangeTooLong(filters)
  const hrefFor = (next: RunFilters) => {
    const { pathname, searchStr, hash } = router.state.location
    const params = new URLSearchParams(searchStr)
    for (const key of FILTER_KEYS) params.delete(key)
    for (const [key, value] of Object.entries(searchParams(next, day))) params.set(key, value)
    const text = params.toString()
    return `${pathname}${text ? `?${text}` : ''}${hash ? `#${hash}` : ''}`
  }
  const setFilters = (next: RunFilters) => {
    void router.navigate({ href: hrefFor(next), resetScroll: false })
  }
  const runs = useRuns(client, id, !tooLong, query)
  const summary = useRunsSummary(client, id, !tooLong, query)
  const waiting = useWaiting(
    api,
    id,
    show.deputy_view !== true && show.instance !== true,
    runs.data?.rows,
  )
  const waitingRuns = new Set(waiting.runIds)
  const [foreign, setForeign] = useState(false)
  const [openFolds, setOpenFolds] = useState<ReadonlySet<string>>(new Set())
  const newestKey = `${queryId}|${(runs.data?.rows ?? []).map((run) => run.id).join(',')}`
  const [loaded, setLoaded] = useState<{ key: string; rows: WorkflowRun[]; more: boolean } | null>(
    null,
  )
  const [loadedFor, setLoadedFor] = useState(queryId)
  const generation = useRef(0)
  if (loadedFor !== queryId) {
    setLoadedFor(queryId)
    setLoaded(null)
    generation.current += 1
  }
  const older = loaded && loaded.key === newestKey ? loaded : null
  const loadOlder = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: async ({ before }: { before: string; key: string }) => {
      const token = generation.current
      return { page: await client.runs(id, before, query), token }
    },
    onSuccess: ({ page, token }, { key }) => {
      if (token !== generation.current) return
      setLoaded((current) => ({
        key,
        rows: [...(current && current.key === key ? current.rows : []), ...page],
        more: page.length >= RUNS_PAGE,
      }))
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  const mayTest = canStartRuns || show.can_test_versions
  const latest = show.versions.reduce<number | null>(
    (newest, v) => (newest === null || v.version_number > newest ? v.version_number : newest),
    null,
  )
  const versionTest = useVersionTest(client, show)
  const { form, formError, checking, unknown } = useStartForm(
    client,
    show,
    mayTest && show.active_version != null,
  )
  const hasNoForm = formError instanceof ApiError && formError.status === 404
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
        canStartRuns={canStartRuns}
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
  if (runs.isPending && !tooLong) return <StateView state="loading" message="Loading runs…" />
  if (runs.isError)
    return <LoadFailed what="the runs" query={runs} reason={workflowError(runs.error)} />

  const canStart = mayTest && show.active_version != null
  const canReplay = isOwner && show.active_version != null
  const latestToTest = show.active_version == null && show.can_test_versions ? latest : null
  const latestRefusal =
    show.versions.find((v) => v.version_number === latestToTest)?.test_refusal ?? undefined
  const newest = runs.data?.rows ?? []
  const schedule = runs.data?.schedule ?? null
  const known = new Set(newest.map((run) => run.id))
  const shown = [...newest, ...(older?.rows ?? []).filter((run) => !known.has(run.id))]
  const hasMore = older?.more ?? newest.length >= RUNS_PAGE
  const atDefault = isDefault(filters, day)
  const stale = runs.isPlaceholderData
  const summaryStale = summary.isPlaceholderData
  const neverRan =
    !tooLong &&
    !stale &&
    !summaryStale &&
    shown.length === 0 &&
    summary.isSuccess &&
    !summary.data.has_runs
  const lastShown = shown[shown.length - 1]
  const startedWord = (run: WorkflowRun) => {
    const when = dateTime(run.started_at ?? run.created_at)
    const twin = shown.some(
      (other) =>
        other.id !== run.id &&
        modeLabel(other) === modeLabel(run) &&
        dateTime(other.started_at ?? other.created_at) === when,
    )
    return twin ? `${when} · ${shortRunId(run.id)}` : when
  }
  const replayMenu = (run: WorkflowRun) =>
    canReplay && show.active_activation_id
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
      : {}
  const costOf = (run: WorkflowRun) => {
    const cost = finishedCost(run.cost, isOpen(run))
    return cost ? `Cost ${cost}` : null
  }
  const items: ActivityItem[] = foldRuns(shown).map((entry): ActivityItem => {
    if (entry.kind === 'fold') {
      const first = entry.runs[0]!
      const oldest = entry.runs[entry.runs.length - 1]!
      const key = first.id
      return {
        id: key,
        tone: 'failed',
        title: `Failed ${entry.runs.length}× since ${sinceWord(oldest.started_at ?? oldest.created_at, now)}`,
        context: entry.reason,
        when: dateTime(first.started_at ?? first.created_at),
        outcome: STATUS_WORDS.failed,
        open: openFolds.has(key),
        onToggle: () =>
          setOpenFolds((current) => {
            const next = new Set(current)
            if (!next.delete(key)) next.add(key)
            return next
          }),
        panel: (
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
            {entry.runs.map((run) => (
              <li key={run.id}>
                <Button type="button" variant="inline" onClick={() => openRun(run.id)}>
                  {[
                    modeLabel(run),
                    startedBy(run),
                    dateTime(run.started_at ?? run.created_at),
                    versionOf(run)?.toLowerCase(),
                    costOf(run),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </Button>
              </li>
            ))}
          </ul>
        ),
      }
    }
    const run = entry.run
    const needsYou = isOpen(run) && waitingRuns.has(run.id)
    const mark = needsYou
      ? { tone: 'needs-you' as const, label: STATUS_WORDS['needs-you'] }
      : runMark(run)
    return {
      id: run.id,
      tone: mark.tone,
      title: modeLabel(run),
      context: startedBy(run),
      detail: [
        runRowNote(run),
        versionOf(run),
        runElapsed(run, now, mark.tone === 'needs-you'),
        costOf(run),
      ]
        .filter(Boolean)
        .join(' · '),
      when: startedWord(run),
      outcome: mark.label,
      onOpen: () => openRun(run.id),
      href: workflowRunHref(id, run.id, show.instance),
      ...replayMenu(run),
    }
  })
  const going = shown.some(isOpen)

  return (
    <SectionCard
      id="workflow-runs"
      title="Runs"
      description={
        show.instance
          ? `Live runs act as ${brand.full} and may only start the granted job.`
          : 'Live runs act with the owner’s authority.'
      }
      actions={
        <>
          {!neverRan && (
            <DateRangeFilter
              value={{ since: filters.since, until: filters.until }}
              presets={RANGE_PRESETS}
              onChange={(range) =>
                setFilters({ ...filters, ...(range.since && range.until ? range : {}) })
              }
            />
          )}
          {canStart && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={start.isPending || checking}
              onClick={() => {
                if (form) {
                  void router.navigate({
                    href: `/workflows/${encodeURIComponent(id)}/form?test=1`,
                  })
                } else if (unknown) {
                  toast.error(workflowError(unknown))
                } else if (formError && !hasNoForm) {
                  toast.error(workflowError(formError))
                } else {
                  start.mutate()
                }
              }}
            >
              {start.isPending ? 'Starting…' : 'Start test run'}
            </Button>
          )}
          {(canStart || canReplay) && (
            <InfoTip label="About test runs and replays">
              {`A test run reads for real and only pretends to write.${
                canReplay ? ' A replay runs the active version over an earlier run’s input.' : ''
              }${show.can_test_versions ? ' To test another saved version, pick it in Versions.' : ''}`}
            </InfoTip>
          )}
          {latestToTest !== null && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={versionTest.isPending}
              disabledReason={latestRefusal}
              onClick={() => versionTest.mutate(latestToTest)}
            >
              {versionTest.isPending ? 'Starting…' : `Test version ${latestToTest}`}
            </Button>
          )}
        </>
      }
    >
      {schedule && (
        <FactList
          layout="properties"
          label="Schedule"
          facts={[
            {
              label: 'Next run',
              value: scheduleValue(schedule),
              title:
                'The earliest time the schedule may start a run, not a promise of the exact minute.',
            },
          ]}
        />
      )}
      {foreign && (
        <Note tone="warn" heading="That run belongs to another workflow">
          Open it from that workflow.
        </Note>
      )}
      {neverRan ? (
        <StateView
          state="empty"
          message={
            canStart
              ? 'This workflow has not run yet. Use Start test run to see what it would do.'
              : latestToTest !== null
                ? latestRefusal
                  ? `This workflow has not run yet. Version ${latestToTest} cannot be tested yet: ${latestRefusal}`
                  : `This workflow has not run yet. Use Test version ${latestToTest} to see what it would do.`
                : 'This workflow has not run yet.'
          }
        />
      ) : (
        <>
          <RunsFilterBar filters={filters} onChange={setFilters} hrefFor={hrefFor} />
          {tooLong && (
            <Note tone="warn" heading="That range is too long">
              Pick a range of at most {MAX_RANGE_DAYS} days.
            </Note>
          )}
          {!tooLong && summary.data && !summaryStale && summary.data.runs > 0 && (
            <FactStrip label="Runs summary" facts={summaryFacts(summary.data, going)} />
          )}
          {!tooLong && summary.isError && (
            <Note
              tone="warn"
              heading="The summary is not available"
              action={{ label: 'Try again', onClick: () => void summary.refetch() }}
            >
              {loadFailureReason(summary.error)}
            </Note>
          )}
          {tooLong ? null : stale ? (
            <StateView state="loading" message="Loading runs…" />
          ) : items.length === 0 ? (
            atDefault ? (
              <StateView
                state="nothing_found"
                message="No runs in the last 30 days. Pick a longer range to see older runs."
              />
            ) : (
              <NothingFound
                filtered
                filtersLead="No runs match these filters"
                onClear={() =>
                  setFilters({ ...filters, view: 'all', groups: [], ...defaultRange(day) })
                }
              />
            )
          ) : (
            <ActivityList
              search={{
                debt: 'Runs load by page (Load older) and the runs endpoint has no text search.',
              }}
              label="Runs"
              layout="table"
              columns={COLUMNS}
              items={items}
            />
          )}
        </>
      )}
      {!tooLong && !stale && items.length > 0 && hasMore && lastShown && (
        <div>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={loadOlder.isPending}
            onClick={() => loadOlder.mutate({ before: lastShown.id, key: newestKey })}
          >
            {loadOlder.isPending
              ? 'Loading…'
              : loadOlder.isError
                ? 'Try loading older runs again'
                : 'Load older runs'}
          </Button>
        </div>
      )}
    </SectionCard>
  )
}
