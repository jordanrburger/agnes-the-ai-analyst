import { Button } from '@keboola/design'
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { AppLink, CodeBlock, ConfirmAction, Note, StatusMark, relativeAgo } from '../../patterns'
import { useAppDetailPlace } from '../data-app-detail/paths'
import { dataAppDetailApi } from '../data-app-detail/api'
import { JobRunDialog } from '../data-app-detail/JobRunDialog'
import { hasParams } from '../job-params/jobParams'
import { JOB_RUN_QUERY_KEY, JOB_RUNS_QUERY_KEY, JOBS_QUERY_KEY } from '../data-app-detail/keys'
import { jobRunMark } from '../data-app-detail/present'
import type { DataAppDetail, DataAppJob } from '../data-app-detail/types'
import { useBrand } from '../../brand'

const POLL_MS = 3000
const TAIL_CHARS = 2000

export const outsideWritesWarning = (brand: string) =>
  `Anything it sends outside ${brand} happens for real.`

function LastRun({ api, slug, job }: { api: ApiClient; slug: string; job: DataAppJob }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const run = job.last_run
  const detail = useQuery({
    queryKey: JOB_RUN_QUERY_KEY(slug, job.name, run?.id ?? ''),
    queryFn: () => client.jobRun(slug, job.name, run?.id ?? ''),
    enabled: Boolean(run),
    refetchInterval: run?.status === 'running' ? POLL_MS : false,
  })
  if (!run) return null
  const tail = (detail.data?.log_tail ?? '').trimEnd()
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
      <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
        <StatusMark {...jobRunMark(run.status)} />
        {run.exit_code !== null && run.exit_code !== undefined ? (
          <span>{`Exit code ${run.exit_code}`}</span>
        ) : null}
        <span className="tw:text-muted-foreground">{relativeAgo(run.started_at, new Date())}</span>
      </span>
      {tail ? (
        <CodeBlock
          code={tail.length > TAIL_CHARS ? tail.slice(-TAIL_CHARS) : tail}
          label={`Output of the last ${job.name} run`}
        />
      ) : null}
    </div>
  )
}

export function DraftJobs({
  api,
  app,
  liveApp,
}: {
  api: ApiClient
  app: DataAppDetail
  liveApp?: DataAppDetail
}) {
  const brand = useBrand()
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const place = useAppDetailPlace()
  const [asking, setAsking] = useState<DataAppJob | null>(null)
  const list = useQuery({
    queryKey: JOBS_QUERY_KEY(app.slug),
    queryFn: () => client.jobs(app.slug),
    retry: false,
    refetchInterval: (query) =>
      query.state.data?.data.some((job) => job.last_run?.status === 'running') ? POLL_MS : false,
  })
  const start = useMutation({
    mutationFn: ({ job, params }: { job: DataAppJob; params?: Record<string, unknown> }) =>
      client.runJob(app.slug, job.name, params),
    meta: { success: 'Started the job in the draft' },
    onSuccess: (_run, { job }) => {
      setAsking(null)
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: JOBS_QUERY_KEY(app.slug) }),
        queryClient.invalidateQueries({ queryKey: JOB_RUNS_QUERY_KEY(app.slug, job.name) }),
      ])
    },
  })
  const jobs = list.data?.data ?? []
  const account = liveApp?.service_account
  if (jobs.length === 0 && !account && !list.data?.jobs_file_error) return null
  const owner = app.owner_name || app.owner_email
  const enabled = list.data?.enabled ?? false
  return (
    <div className="tw:flex tw:max-h-64 tw:flex-col tw:gap-2 tw:overflow-auto">
      <Note tone="neutral">
        {`Preview reads data as ${owner}, the app's owner.${account ? ` Live runs as ${account.name ?? account.id}.` : ''}`}{' '}
        <AppLink href={`${place.page(app.slug)}#logs`}>Draft logs</AppLink>
      </Note>
      {list.data?.jobs_file_error ? (
        <Note tone="neutral">{`agnes-config/jobs.json could not be read: ${list.data.jobs_file_error}.`}</Note>
      ) : null}
      {jobs.map((job) => (
        <div
          key={job.name}
          className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1 tw:rounded-md tw:border tw:border-border tw:p-2"
        >
          <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
            <div className="tw:flex tw:min-w-0 tw:flex-col">
              <strong className="tw:text-sm">{job.name}</strong>
              <code className="tw:text-xs tw:wrap-anywhere">{job.command}</code>
            </div>
            {app.can_edit ? (
              <Button
                variant="secondary"
                size="small"
                disabled={!enabled || start.isPending || job.last_run?.status === 'running'}
                disabledReason={!enabled ? 'App jobs are switched off on this instance' : undefined}
                onClick={() => setAsking(job)}
              >
                Run in draft
              </Button>
            ) : null}
          </div>
          {job.applies_after_publish ? (
            <span className="tw:text-xs tw:text-muted-foreground">
              The schedule applies after you publish.
            </span>
          ) : null}
          <LastRun api={api} slug={app.slug} job={job} />
        </div>
      ))}
      {asking && hasParams(asking.params) ? (
        <JobRunDialog
          job={asking}
          title={`Run ${asking.name} in the draft`}
          lead={outsideWritesWarning(brand.full)}
          runLabel="Run in draft"
          busy={start.isPending}
          error={start.isError ? humanError(start.error) : undefined}
          onRun={(params) => start.mutate({ job: asking, params })}
          onClose={() => {
            start.reset()
            setAsking(null)
          }}
        />
      ) : null}
      <ConfirmAction
        open={asking !== null && !hasParams(asking.params)}
        title={`Run ${asking?.name ?? ''} in the draft?`}
        body={outsideWritesWarning(brand.full)}
        confirmLabel="Run in draft"
        busyLabel="Starting…"
        busy={start.isPending}
        tone="primary"
        error={start.isError ? humanError(start.error) : undefined}
        onCancel={() => {
          start.reset()
          setAsking(null)
        }}
        onConfirm={() => {
          if (asking) start.mutate({ job: asking })
        }}
      />
    </div>
  )
}
