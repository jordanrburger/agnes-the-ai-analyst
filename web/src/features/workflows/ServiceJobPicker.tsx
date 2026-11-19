import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, Note, StateView } from '../../patterns'
import type { FormField, FormValues } from '../../patterns/FormPage'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import type { ServiceApp } from './instanceJob'
import { APP_JOBS_KEY, SERVICE_APPS_KEY } from './keys'
import type { AppJob } from './types'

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
