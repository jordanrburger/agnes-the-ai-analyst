import type { DataAppRow, WorkflowJobGrant, WorkflowShow } from './types'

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
    '  usd: 1',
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

function sameJob(a: JobRef, b: JobRef): boolean {
  return a.app === b.app && a.job === b.job
}

function latestNumber(show: WorkflowShow): number | null {
  return show.versions[0]?.version_number ?? show.version?.version_number ?? null
}

export function grantProblem(show: WorkflowShow): string | null {
  if (!show.instance) return null
  const grant = show.job_grant ?? null
  const wanted = jobsOfDefinition(show.version?.definition)
  if (!grant)
    return wanted[0]
      ? `Every run stops at its first step until it is granted ${wanted[0].job} of ${wanted[0].app}, the job its definition starts.`
      : 'Every run stops at its first step until it is granted the job its definition starts.'
  const other = wanted.find((ref) => !grantMatches(grant, ref))
  if (!other) return null
  const latest = latestNumber(show)
  const active = show.active_version ?? null
  if (active !== null && latest !== null && latest !== active)
    return `Version ${latest} starts ${other.job} of ${other.app}, but the workflow is granted ${grant.job_name} of ${grant.app_slug}, which version ${active} may start. Grant ${other.job} and activate version ${latest} in one step, so version ${active} keeps its job until then.`
  return `Its definition starts ${other.job} of ${other.app}, but it is granted ${grant.job_name} of ${grant.app_slug}, so that step fails. Grant the job the definition starts.`
}

export interface GrantImpact {
  breaks: { version: number; job: JobRef } | null
  activates: number | null
}

export function grantImpact(
  show: WorkflowShow,
  activeDefinition: unknown,
  picked: JobRef,
): GrantImpact {
  const none: GrantImpact = { breaks: null, activates: null }
  if (!show.instance || !picked.app || !picked.job) return none
  const active = show.active_version ?? null
  const latest = latestNumber(show)
  const other =
    active === null
      ? undefined
      : jobsOfDefinition(activeDefinition).find((ref) => !sameJob(ref, picked))
  const latestJobs = jobsOfDefinition(show.version?.definition)
  const activates =
    latest !== null &&
    latest !== active &&
    show.version?.version_number === latest &&
    latestJobs.length > 0 &&
    latestJobs.every((ref) => sameJob(ref, picked))
      ? latest
      : null
  return {
    breaks: active !== null && other ? { version: active, job: other } : null,
    activates: other ? activates : null,
  }
}

export function suggestedJob(show: WorkflowShow): JobRef | null {
  const grant = show.job_grant ?? null
  const wanted = jobsOfDefinition(show.version?.definition)
  if (wanted[0]) return wanted[0]
  return grant ? { app: grant.app_slug, job: grant.job_name } : null
}
