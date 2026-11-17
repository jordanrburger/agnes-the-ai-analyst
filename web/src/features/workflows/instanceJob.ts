import type { DataAppRow, WorkflowJobGrant, WorkflowShow } from './types'

export const INSTANCE = 'instance-job'

export const GOAL_MAX = 500

export const MINUTES_MAX = 1440

export const SCHEDULE_PATTERN =
  '^(every ((1[5-9]|[2-9][0-9]|[1-9][0-9]{2,})m|[1-9][0-9]*h)|after [1-9][0-9]*[mh]|cron( \\S+){5})$'

export type Starts = 'manual' | 'schedule'

export interface ServiceApp {
  slug: string
  name: string
  accountId: string
  accountName: string | null
}

export interface JobRef {
  app: string
  job: string
}

export interface InstanceDraft {
  app: string
  appName: string
  job: string
  goal: string
  starts: Starts
  schedule: string
  minutes: number
}

export function serviceAppsOf(apps: readonly DataAppRow[]): ServiceApp[] {
  return apps
    .flatMap((app) =>
      app.data_identity === 'service_account' &&
      app.service_account?.active === true &&
      app.is_draft !== true &&
      app.repo_mode !== 'linked'
        ? [
            {
              slug: app.slug,
              name: app.name.trim() || app.slug,
              accountId: app.service_account.id,
              accountName: app.service_account.name?.trim() || null,
            },
          ]
        : [],
    )
    .sort((a, b) => a.name.localeCompare(b.name))
}

export function workflowNameOf(app: string, job: string): string {
  const name = `${app}-${job}`
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-+/, '')
    .slice(0, 63)
    .replace(/-+$/, '')
  return name || 'instance-job'
}

export function defaultGoal(appName: string, job: string): string {
  return `Start the ${job} job of ${appName}`
}

export function defaultTitle(appName: string, job: string): string {
  return `${appName}: ${job}`
}

export function instanceDefinition(draft: InstanceDraft): string {
  const goal = draft.goal.trim() || defaultGoal(draft.appName, draft.job)
  return [
    `workflow: ${workflowNameOf(draft.app, draft.job)}`,
    `goal: ${JSON.stringify(goal)}`,
    ...(draft.starts === 'schedule'
      ? ['trigger:', `  schedule: ${JSON.stringify(draft.schedule.trim())}`]
      : ['trigger: manual']),
    'budget:',
    `  minutes: ${draft.minutes}`,
    'do:',
    '  - run_job:',
    '      call: app.run_job',
    '      approval: none',
    '      input:',
    `        app: ${JSON.stringify(draft.app)}`,
    `        job: ${JSON.stringify(draft.job)}`,
    '',
  ].join('\n')
}

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

export function jobsOfDefinition(definition: unknown): JobRef[] {
  const steps = record(definition)?.do
  if (!Array.isArray(steps)) return []
  return steps.flatMap((item) =>
    Object.values(record(item) ?? {}).flatMap((body) => {
      const step = record(body)
      if (!step || (step.call ?? step.action) !== 'app.run_job') return []
      const input = record(step.input)
      return typeof input?.app === 'string' && typeof input.job === 'string'
        ? [{ app: input.app, job: input.job }]
        : []
    }),
  )
}

export function grantMatches(grant: WorkflowJobGrant, ref: JobRef): boolean {
  return grant.app_slug === ref.app && grant.job_name === ref.job
}

export function grantProblem(show: WorkflowShow): string | null {
  if (!show.instance) return null
  const grant = show.job_grant ?? null
  const wanted = jobsOfDefinition(show.version?.definition)
  if (!grant)
    return wanted[0]
      ? `It may start no job yet, so every run stops at its first step. Grant it ${wanted[0].job} of ${wanted[0].app}, the job its definition starts.`
      : 'It may start no job yet, so every run stops at its first step. Grant it the job its definition starts.'
  const other = wanted.find((ref) => !grantMatches(grant, ref))
  return other
    ? `Its definition starts ${other.job} of ${other.app}, but it may start only ${grant.job_name} of ${grant.app_slug}. Grant the job the definition starts, or that step fails.`
    : null
}

export function suggestedJob(show: WorkflowShow): JobRef | null {
  const grant = show.job_grant ?? null
  const wanted = jobsOfDefinition(show.version?.definition)
  if (wanted[0]) return wanted[0]
  return grant ? { app: grant.app_slug, job: grant.job_name } : null
}
