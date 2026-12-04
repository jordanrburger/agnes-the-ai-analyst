import type { ApiClient } from '../../api/client'
import { parseEnv } from './env'
import { sectionOf } from '../app-menu/model'
import { useAppMenuList } from '../app-menu/useAppMenuList'
import {
  useAgentAccessQuery,
  useAlertsQuery,
  useJobsQuery,
  useSecretsQuery,
  useTablesQuery,
} from './queries'
import { NO_SECTIONS, type SectionVisibility } from './sectionVisibility'
import {
  FILES_UNAVAILABLE_SUMMARY,
  agentsSummary,
  alertsSummary,
  appMenuSummary,
  environmentSummary,
  failedJobs,
  filesSummary,
  jobsSummary,
  runtimeSummary,
  tablesSummary,
} from './summaries'
import type { DataAppDetail, DataAppJob } from './types'
import { useFilesQuery } from './useFilesQuery'

export interface SectionSummaries {
  agents?: string
  settings?: string
  environment?: string
  jobs?: string
  tables?: string
  files?: string
  alerts?: string
  appMenu?: string
  failedJobs: DataAppJob[]
}

export const useSectionSummaries = (
  api: ApiClient,
  app: DataAppDetail | undefined,
  brand: string,
  visible: SectionVisibility = NO_SECTIONS,
): SectionSummaries => {
  const slug = app?.slug ?? ''
  const agents = useAgentAccessQuery(api, slug, visible.agents)
  const secrets = useSecretsQuery(api, slug, visible.settings)
  const jobs = useJobsQuery(api, slug, visible.jobs)
  const tables = useTablesQuery(api, slug, visible.tables)
  const files = useFilesQuery(api, slug, visible.files)
  const alerts = useAlertsQuery(api, slug, visible.alerts)
  const menu = useAppMenuList(api, visible.appMenu)
  const jobList = visible.jobs ? (jobs.data?.data ?? []) : []
  return {
    agents: visible.agents && agents.data ? agentsSummary(agents.data) : undefined,
    settings: visible.settings && app ? runtimeSummary(app) : undefined,
    environment:
      visible.settings && app && secrets.data
        ? environmentSummary(parseEnv(app.env).length, secrets.data.secrets.length)
        : undefined,
    jobs: visible.jobs && jobs.data ? jobsSummary(jobs.data.data) : undefined,
    tables: visible.tables && tables.data ? tablesSummary(tables.data.tables) : undefined,
    files: !visible.files
      ? undefined
      : files.unavailableReason !== null
        ? FILES_UNAVAILABLE_SUMMARY
        : files.query.data
          ? filesSummary(files.query.data)
          : undefined,
    alerts: visible.alerts && alerts.data ? alertsSummary(alerts.data, brand) : undefined,
    appMenu:
      visible.appMenu && menu.data
        ? appMenuSummary(sectionOf(menu.data.sections, slug) !== null)
        : undefined,
    failedJobs: failedJobs(jobList),
  }
}
