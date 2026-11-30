import { Button, ClipboardButton } from '@keboola/design'
import { useLocation, useNavigate } from '@tanstack/react-router'
import { useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  AppLink,
  CodeBlock,
  DialogShell,
  FactList,
  IndexBody,
  Note,
  StateView,
  StatusMark,
  Timestamp,
  dayAndClock,
  relativeAgo,
  type Column,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { hasParams } from '../job-params/jobParams'
import { dataAppDetailApi } from './api'
import { durationWords } from './deploymentFormat'
import { JobRunDialog } from './JobRunDialog'
import { JOB_RUN_QUERY_KEY, JOB_RUNS_QUERY_KEY, JOBS_QUERY_KEY } from './keys'
import { jobRunMark } from './present'
import { useJobsQuery } from './queries'
import type { DataAppDetail, DataAppJob, DataAppJobRun, DataAppJobRunDetail } from './types'

const POLL_MS = 5000
const RUNNABLE_STATES = new Set(['running', 'sleeping', 'deploying'])

const ENDING: Record<string, string> = {
  timed_out: 'Stopped at its time limit',
  lost: 'Its container was gone before it finished',
}

export function outcomeLine(run: DataAppJobRun): string {
  return ENDING[run.status] || run.summary
}

function startedBy(run: DataAppJobRun): ReactNode {
  const workflow = run.started_by_workflow
  if (workflow)
    return (
      <span>
        Workflow <AppLink href={workflow.url}>{workflow.title}</AppLink>
      </span>
    )
  if (run.started_by) return run.started_by
  if (run.triggered_by === 'schedule') return 'The schedule'
  return run.triggered_by_email || run.triggered_by
}

export function jobRunLink(search = window.location.search): { job: string; run: string } | null {
  const params = new URLSearchParams(search)
  const job = params.get('job')
  const run = params.get('job_run')
  return job && run ? { job, run } : null
}

function nextRunWords(nextRunAt: string, now: Date): string {
  return `Next ${dayAndClock(nextRunAt, now)}, your time`
}

function timeoutWords(seconds: number): string {
  if (seconds % 3600 === 0) return `${seconds / 3600} h`
  if (seconds % 60 === 0) return `${seconds / 60} min`
  return `${seconds} s`
}

function LastRun({ run, now }: { run: DataAppJobRun | null | undefined; now: Date }) {
  if (!run) return <StatusMark tone="scheduled" />
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
      <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
        <StatusMark {...jobRunMark(run.status)} />
        <span className="tw:text-sm tw:text-muted-foreground">
          {relativeAgo(run.started_at, now)}
        </span>
      </span>
      {outcomeLine(run) && (
        <span className="tw:text-xs tw:text-muted-foreground tw:wrap-anywhere">
          {outcomeLine(run)}
        </span>
      )}
    </div>
  )
}

function RunDetailBody({ detail, timeout }: { detail: DataAppJobRunDetail; timeout: number }) {
  const log = detail.log_tail || ''
  return (
    <div id="dda-job-run-detail" className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <StatusMark {...jobRunMark(detail.status)} />
      <FactList
        facts={[
          ...(ENDING[detail.status]
            ? [{ label: 'How it ended', value: ENDING[detail.status] }]
            : []),
          { label: 'Exit code', value: detail.exit_code ?? '—' },
          { label: 'Started', value: <Timestamp value={detail.started_at} /> },
          { label: 'Finished', value: <Timestamp value={detail.finished_at} /> },
          { label: 'Took', value: durationWords(detail.started_at, detail.finished_at) },
          { label: 'Started by', value: startedBy(detail) },
          ...(detail.params && Object.keys(detail.params).length > 0
            ? [
                {
                  label: 'Params',
                  value: (
                    <code className="tw:text-xs tw:wrap-anywhere">
                      {JSON.stringify(detail.params)}
                    </code>
                  ),
                },
              ]
            : []),
          { label: 'Time limit', value: timeoutWords(timeout) },
          { label: 'Last line', value: detail.summary || '—' },
        ]}
      />
      <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <strong className="tw:text-sm">Output</strong>
          <span className="tw:text-xs tw:text-muted-foreground">
            The last 64 KiB the run printed
          </span>
          {log && (
            <ClipboardButton text={log} tooltip="Copied" variant="secondary" size="small">
              Copy output
            </ClipboardButton>
          )}
        </div>
        <CodeBlock code={log || '(empty)'} label="Job run output" />
      </div>
    </div>
  )
}

function RunDetailDialog({
  api,
  app,
  job,
  runId,
  onClose,
}: {
  api: ApiClient
  app: DataAppDetail
  job: DataAppJob
  runId: string
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const detail = useQuery({
    queryKey: JOB_RUN_QUERY_KEY(app.slug, job.name, runId),
    queryFn: () => client.jobRun(app.slug, job.name, runId),
  })
  return (
    <DialogShell
      open
      title={`Run of ${job.name}`}
      onDismiss={onClose}
      actions={
        <Button type="button" variant="primary" onClick={onClose}>
          Close
        </Button>
      }
    >
      {detail.isPending ? (
        <StateView state="loading" message="Loading the run…" />
      ) : detail.isError || !detail.data ? (
        <StateView
          state="failed"
          message={humanError(detail.error)}
          action={
            <Button type="button" variant="secondary" onClick={() => void detail.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <RunDetailBody detail={detail.data} timeout={detail.data.timeout_s} />
      )}
    </DialogShell>
  )
}

function RunsDialog({
  api,
  app,
  job,
  initialRun,
  onClose,
}: {
  api: ApiClient
  app: DataAppDetail
  job: DataAppJob
  initialRun?: string | null
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const [openRun, setOpenRun] = useState<string | null>(initialRun ?? null)
  const runs = useQuery({
    queryKey: JOB_RUNS_QUERY_KEY(app.slug, job.name),
    queryFn: () => client.jobRuns(app.slug, job.name),
    refetchInterval: (query) =>
      query.state.data?.data.some((run) => run.status === 'running') ? POLL_MS : false,
  })
  const now = new Date()
  const columns: Column<DataAppJobRun>[] = [
    { id: 'state', header: 'State', cell: (run) => <StatusMark {...jobRunMark(run.status)} /> },
    { id: 'started', header: 'Started', cell: (run) => dayAndClock(run.started_at, now) },
    { id: 'took', header: 'Took', cell: (run) => durationWords(run.started_at, run.finished_at) },
    { id: 'exit', header: 'Exit code', cell: (run) => run.exit_code ?? '—' },
    { id: 'by', header: 'Started by', cell: startedBy },
    {
      id: 'summary',
      header: 'Summary',
      cell: (run) => <span className="tw:text-sm tw:wrap-anywhere">{outcomeLine(run) || '—'}</span>,
    },
  ]
  return (
    <DialogShell
      open
      size="wide"
      title={`Runs of ${job.name}`}
      body={`The last 50 runs are kept, newest first. ${job.schedule_words}.`}
      onDismiss={onClose}
      actions={
        <Button type="button" variant="primary" onClick={onClose}>
          Close
        </Button>
      }
    >
      <div id="dda-job-runs">
        <IndexBody
          columns={columns}
          rows={runs.data?.data ?? []}
          rowKey={(run) => run.id}
          state={runs.isPending ? 'loading' : runs.isError ? 'failed' : 'ready'}
          tableClassName="ds-table"
          messages={{
            loading: 'Loading runs…',
            empty: 'This job has not run yet.',
            failed: humanError(runs.error),
          }}
          view="table"
          rowActions={{
            label: () => 'Actions for this run',
            menu: (run) => [{ label: 'Show what it printed', onSelect: () => setOpenRun(run.id) }],
          }}
        />
      </div>
      {openRun && (
        <RunDetailDialog
          api={api}
          app={app}
          job={job}
          runId={openRun}
          onClose={() => setOpenRun(null)}
        />
      )}
    </DialogShell>
  )
}

export function JobsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const linked = jobRunLink(useLocation().searchStr)
  const navigate = useNavigate()
  const closeLinked = () =>
    void navigate({
      to: '.',
      search: (prev) => ({ ...prev, job: undefined, job_run: undefined }),
      hash: true,
      resetScroll: false,
      hashScrollIntoView: false,
      replace: true,
    })
  const [runsOf, setRunsOf] = useState<DataAppJob | null>(null)
  const [asking, setAsking] = useState<DataAppJob | null>(null)
  const list = useJobsQuery(api, app.slug)
  const start = useMutation({
    mutationFn: ({ job, params }: { job: DataAppJob; params?: Record<string, unknown> }) =>
      client.runJob(app.slug, job.name, params),
    onSuccess: (_run, { job }) => {
      toast(`Started ${job.name}`, 'success')
      setAsking(null)
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: JOBS_QUERY_KEY(app.slug) }),
        queryClient.invalidateQueries({ queryKey: JOB_RUNS_QUERY_KEY(app.slug, job.name) }),
      ])
    },
    onError: (e: unknown) => {
      if (!asking) toast.error(humanError(e))
    },
  })
  const enabled = list.data?.enabled ?? false
  const now = new Date()
  const columns: Column<DataAppJob>[] = [
    {
      id: 'job',
      header: 'Job',
      cell: (job) => (
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
          <strong className="tw:text-sm">{job.name}</strong>
          <code className="tw:text-xs tw:wrap-anywhere">{job.command}</code>
        </div>
      ),
    },
    {
      id: 'schedule',
      header: 'Schedule',
      cell: (job) => (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <span className="tw:text-sm">{job.schedule_words}</span>
          <span className="tw:text-xs tw:text-muted-foreground">
            {job.next_run_at
              ? nextRunWords(job.next_run_at, now)
              : `Time limit ${timeoutWords(job.timeout_s)}`}
          </span>
        </div>
      ),
    },
    { id: 'last', header: 'Last run', cell: (job) => <LastRun run={job.last_run} now={now} /> },
  ]
  const runnable = Boolean(app.deployed_sha) && RUNNABLE_STATES.has(app.state)
  const linkedJob = linked ? (list.data?.data.find((job) => job.name === linked.job) ?? null) : null
  return (
    <div id="dda-jobs-panel" className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Commands the deployed agnes-config/jobs.json declares, each run in its own container from
        the app&apos;s deployed code, with the app&apos;s secrets and data access. A run reaches the
        internet only through this instance&apos;s egress proxy, which allows any public host; a
        list of hosts for one app is not available yet.
      </p>
      {list.data && !enabled && (
        <Note tone="neutral">
          App jobs are switched off on this instance, so these jobs do not run. An admin turns them
          on in Instance settings.
        </Note>
      )}
      <IndexBody
        columns={columns}
        rows={list.data?.data ?? []}
        rowKey={(job) => job.name}
        state={list.isPending ? 'loading' : list.isError ? 'failed' : 'ready'}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading jobs…',
          empty: 'No jobs yet. Declare them in agnes-config/jobs.json and deploy the app.',
          failed: humanError(list.error),
        }}
        view="table"
        rowActions={{
          label: (job) => `Actions for ${job.name}`,
          quick: (job) =>
            enabled && runnable && job.last_run?.status !== 'running' ? (
              <Button
                variant="secondary"
                size="small"
                disabled={start.isPending}
                onClick={() => (hasParams(job.params) ? setAsking(job) : start.mutate({ job }))}
              >
                {start.isPending && start.variables?.job.name === job.name
                  ? 'Starting…'
                  : 'Run now'}
              </Button>
            ) : null,
          menu: (job) => [{ label: 'Show runs', onSelect: () => setRunsOf(job) }],
        }}
      />
      {runsOf && <RunsDialog api={api} app={app} job={runsOf} onClose={() => setRunsOf(null)} />}
      {!runsOf && linked && linkedJob && (
        <RunsDialog
          api={api}
          app={app}
          job={linkedJob}
          initialRun={linked.run}
          onClose={closeLinked}
        />
      )}
      {asking && (
        <JobRunDialog
          job={asking}
          busy={start.isPending}
          error={start.isError ? humanError(start.error) : undefined}
          onRun={(params) => start.mutate({ job: asking, params })}
          onClose={() => {
            start.reset()
            setAsking(null)
          }}
        />
      )}
    </div>
  )
}
