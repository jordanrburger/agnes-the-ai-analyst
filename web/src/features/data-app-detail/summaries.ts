import { formatBytes, formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { ownerNameOf, readsAs, whoCanOpen } from './accessWords'
import type { components } from '../../api/schema'
import type {
  AgentAccess,
  DataAppDetail,
  DataAppFilesList,
  DataAppJob,
  DataAppTable,
} from './types'

export const IDLE_TIMEOUT_DEFAULT = 1800

const FAILED_RUN = new Set(['failed', 'timed_out', 'lost'])

const SIZE_WORDS: Record<string, string> = {
  xsmall: 'Xsmall',
  small: 'Small',
  medium: 'Medium',
  large: 'Large',
}

export const formatIdleTimeout = (seconds: number): string =>
  seconds % 3600 === 0 ? pluralize(seconds / 3600, 'hour') : pluralize(seconds / 60, 'minute')

const joined = (...parts: (string | null)[]): string =>
  parts.filter((part): part is string => Boolean(part)).join(' · ')

export const agentsSummary = (access: AgentAccess): string => {
  if (!access.enabled) return 'Off · no agent can read it'
  if (access.status === 'needs_description') return 'On · needs a description first'
  if (access.status === 'needs_sync') return 'On · needs sync'
  const allowed = access.allowed_agents ?? null
  if (allowed === null) return 'On · every agent'
  if (allowed.length === 0) return 'On · no agent picked'
  return joined('On', pluralize(allowed.length, 'agent'))
}

export const accessSummary = (app: Pick<DataAppDetail, 'visibility'>): string =>
  whoCanOpen(app.visibility)

export const identitySummary = (app: DataAppDetail): string =>
  readsAs({
    dataIdentity: app.data_identity,
    isOwner: app.my_role === 'owner',
    ownerName: ownerNameOf(app),
    serviceAccountName: app.service_account?.name ?? null,
    serviceAccountActive: app.service_account?.active ?? null,
  })

const sizeWord = (app: Pick<DataAppDetail, 'size' | 'resources'>): string | null => {
  const word = app.size ? SIZE_WORDS[app.size] : undefined
  if (word) return word
  return app.resources ? 'Custom size' : null
}

export const runtimeSummary = (
  app: Pick<DataAppDetail, 'size' | 'resources' | 'idle_timeout_s' | 'sleep_mode'>,
): string => {
  const verb = app.sleep_mode === 'pause' ? 'pauses' : 'sleeps'
  const after = formatIdleTimeout(app.idle_timeout_s ?? IDLE_TIMEOUT_DEFAULT)
  return joined(sizeWord(app), `${verb} after ${after}`)
}

export const environmentSummary = (variables: number, secrets: number): string => {
  if (variables === 0 && secrets === 0) return 'No variables or secrets'
  return joined(
    variables === 0 ? 'no variables' : pluralize(variables, 'variable'),
    secrets === 0 ? 'no secrets' : pluralize(secrets, 'secret'),
  ).replace(/^./, (first) => first.toUpperCase())
}

export const failedJobs = (jobs: DataAppJob[]): DataAppJob[] =>
  jobs.filter((job) => job.last_run && FAILED_RUN.has(job.last_run.status))

export const jobsSummary = (jobs: DataAppJob[]): string => {
  if (jobs.length === 0) return 'No jobs'
  const failing = failedJobs(jobs).length
  if (failing === 0) return pluralize(jobs.length, 'job')
  return joined(
    pluralize(jobs.length, 'job'),
    failing > 1 ? `${formatNumber(failing)} failed` : 'last run failed',
  )
}

export const tablesSummary = (tables: DataAppTable[]): string => {
  if (tables.length === 0) return 'No tables'
  const [only, ...rest] = tables
  return joined(
    pluralize(tables.length, 'table'),
    only && rest.length === 0 ? only.table_name : null,
  )
}

export const FILES_UNAVAILABLE_SUMMARY = 'Not available on this instance'

export const filesSummary = (files: DataAppFilesList): string =>
  files.count === 0
    ? 'No files'
    : joined(pluralize(files.count, 'file'), formatBytes(files.total_bytes))

type Alerts = components['schemas']['DataAppAlertsOut']

export const alertsSummary = (
  { settings, slack_channels, webhooks }: Alerts,
  brand: string,
): string => {
  if (settings.events.length === 0) return 'Off'
  const activeHooks = webhooks.filter(
    (hook) => hook.active && hook.events.some((event) => settings.events.includes(event)),
  ).length
  const destinations = joined(
    settings.bell ? `${brand} bell` : null,
    settings.telegram && settings.telegram_status === 'ready' ? 'Telegram' : null,
    slack_channels.length > 0 ? pluralize(slack_channels.length, 'Slack channel') : null,
    activeHooks > 0 ? pluralize(activeHooks, 'webhook') : null,
  )
  return destinations || 'Off'
}

export const appMenuSummary = (shown: boolean): string =>
  shown ? 'Shown in the left menu' : 'Not in the left menu'
