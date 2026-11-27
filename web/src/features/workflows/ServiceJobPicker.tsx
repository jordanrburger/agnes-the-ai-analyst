import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, Note, StateView } from '../../patterns'
import type { FormField, FormValues } from '../../patterns/FormPage'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import type { ServiceApp } from './instanceJob'
import { APP_JOBS_KEY, SERVICE_APPS_KEY } from './keys'
import { workflowPage } from './paths'
import type { AppJobChoices } from './editor/fields'
import type { AppJob, WorkflowShow } from './types'

export interface ServiceJobs {
  app: string
  setApp: (slug: string) => void
  apps: ServiceApp[]
  jobs: AppJob[]
  chosenApp: ServiceApp | null
  ready: boolean
  fields: FormField[]
  blockedReason: (values: FormValues) => string | undefined
  appState: ReactNode
  jobState: ReactNode
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function onOwnSchedule(job: AppJob): boolean {
  return job.schedule !== 'manual'
}

export function useServiceJobs(client: WorkflowsApi, initialApp: string): ServiceJobs {
  const [app, setApp] = useState(initialApp)
  const apps = useQuery({ queryKey: SERVICE_APPS_KEY, queryFn: client.serviceApps, retry: false })
  const jobs = useQuery({
    queryKey: APP_JOBS_KEY(app),
    queryFn: () => client.appJobs(app),
    enabled: app !== '' && apps.data?.some((row) => row.slug === app) === true,
    retry: false,
  })
  const appRows = apps.data ?? []
  const jobRows = jobs.data ?? []
  const chosenApp = appRows.find((row) => row.slug === app) ?? null
  const appsOff = apps.error instanceof ApiError && apps.error.status === 404

  const appState: ReactNode = apps.isPending ? (
    <StateView state="loading" message="Loading the apps that run as a service account…" />
  ) : apps.isError ? (
    <StateView
      state="failed"
      message={
        appsOff
          ? 'Apps are not turned on here, so there is no job to start.'
          : `Could not load the apps: ${workflowError(apps.error)}`
      }
      action={
        appsOff ? undefined : (
          <Button type="button" variant="secondary" onClick={() => void apps.refetch()}>
            Try again
          </Button>
        )
      }
    />
  ) : appRows.length === 0 ? (
    <StateView
      state="empty"
      message="No app runs as a service account yet. Bind an app to a service account under Data identity on its page and deploy it so its jobs exist, then come back."
      action={<AppLink href="/apps">Open Apps</AppLink>}
    />
  ) : null

  const jobState: ReactNode =
    chosenApp === null ? null : jobs.isPending ? (
      <StateView state="loading" message={`Loading the jobs of ${chosenApp.name}…`} />
    ) : jobs.isError ? (
      <StateView
        state="failed"
        message={`Could not load the jobs of ${chosenApp.name}: ${workflowError(jobs.error)}`}
        action={
          <Button type="button" variant="secondary" onClick={() => void jobs.refetch()}>
            Try again
          </Button>
        }
      />
    ) : jobRows.length === 0 ? (
      <Note tone="warn" role="status">
        {chosenApp.name} declares no jobs. Add one to its agnes-config/jobs.json and deploy it, or
        pick another app.
      </Note>
    ) : null

  const fields: FormField[] = [
    {
      kind: 'select',
      name: 'app',
      label: 'App',
      required: true,
      options: appRows.map((row) => ({
        value: row.slug,
        label: row.name,
        hint: `as ${row.accountName ?? row.accountId}`,
      })),
      help: 'Only apps bound to an active service account are listed.',
    },
    {
      kind: 'select',
      name: 'job',
      label: 'Job',
      required: true,
      visibleWhen: (values) => text(values.app) !== '' && jobRows.length > 0,
      options: jobRows.map((job) => ({
        value: job.name,
        label: job.name,
        hint: job.schedule_words,
        unavailable: onOwnSchedule(job)
          ? 'Runs on its own schedule; set it to manual first'
          : undefined,
      })),
      help: [
        chosenApp
          ? `It runs with the rights of ${chosenApp.accountName ?? chosenApp.accountId}, never yours.`
          : '',
        jobRows.some(onOwnSchedule)
          ? 'A job that runs on its own schedule cannot be picked: set its schedule to manual in the app’s agnes-config/jobs.json and deploy the app, so only this workflow starts it.'
          : '',
      ]
        .filter(Boolean)
        .join(' '),
    },
  ]

  const blockedReason = (values: FormValues): string | undefined => {
    if (apps.isPending) return 'Loading the apps…'
    if (appRows.length === 0) return 'No app runs as a service account yet.'
    if (chosenApp === null) return 'Pick the app whose job it starts.'
    if (jobs.isPending) return 'Loading the app’s jobs…'
    const job = jobRows.find((row) => row.name === text(values.job))
    if (!job) return 'Pick the job it starts.'
    if (onOwnSchedule(job))
      return `${job.name} runs on its own schedule. Set its schedule to manual first, or pick another job.`
    return undefined
  }

  return {
    app,
    setApp,
    apps: appRows,
    jobs: jobRows,
    chosenApp,
    ready: appRows.length > 0,
    fields,
    blockedReason,
    appState,
    jobState,
  }
}

export function useServiceAppNames(
  client: WorkflowsApi,
  enabled: boolean,
): ReadonlyMap<string, string> {
  const apps = useQuery({
    queryKey: SERVICE_APPS_KEY,
    queryFn: client.serviceApps,
    retry: false,
    enabled,
  })
  return useMemo(() => new Map((apps.data ?? []).map((row) => [row.slug, row.name])), [apps.data])
}

export function useAppJobChoices(
  client: WorkflowsApi,
  show: WorkflowShow,
  app: string | null,
): AppJobChoices | undefined {
  const apps = useQuery({
    queryKey: SERVICE_APPS_KEY,
    queryFn: client.serviceApps,
    retry: false,
    enabled: app !== null,
  })
  const known = app !== null && app !== '' && apps.data?.some((row) => row.slug === app) === true
  const jobs = useQuery({
    queryKey: APP_JOBS_KEY(app ?? ''),
    queryFn: () => client.appJobs(app ?? ''),
    enabled: known,
    retry: false,
  })
  const grant = show.job_grant ?? null
  const id = show.artifact_id
  return useMemo(() => {
    if (app === null) return undefined
    return {
      apps: (apps.data ?? []).map((row) => ({
        slug: row.slug,
        name: row.name,
        account: row.accountName ?? row.accountId,
      })),
      jobs: (jobs.data ?? []).map((job) => ({
        name: job.name,
        words: job.schedule_words ?? undefined,
        ownSchedule: onOwnSchedule(job),
        params: job.params ?? undefined,
      })),
      loading: apps.isPending || (known && jobs.isPending),
      grant: (picked: string, job: string): ReactNode => {
        if (!job) return 'Pick the job it starts.'
        if (grant && grant.app_slug === picked && grant.job_name === job)
          return 'Granted to this workflow.'
        const may = grant
          ? `this workflow may start ${grant.job_name} of ${grant.app_name ?? grant.app_slug}`
          : 'this workflow may start no job yet'
        return (
          <>
            {`Not granted: ${may}. `}
            <AppLink href={`${workflowPage(id, true)}?tab=settings#workflow-job-grant`}>
              {grant ? 'Change job…' : 'Grant job…'}
            </AppLink>
          </>
        )
      },
      appHelp: (help: string, picked: string): ReactNode =>
        picked && apps.data?.some((row) => row.slug === picked) ? (
          <>
            {`${help} `}
            <AppLink href={`/apps/detail/${encodeURIComponent(picked)}#environment`} external>
              Open app settings
            </AppLink>
          </>
        ) : (
          help
        ),
    }
  }, [app, apps.data, apps.isPending, jobs.data, jobs.isPending, known, grant, id])
}
