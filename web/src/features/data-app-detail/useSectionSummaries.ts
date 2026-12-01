import type { ApiClient } from '../../api/client'
import { parseEnv } from './env'
import { useAgentAccessQuery, useJobsQuery, useSecretsQuery, useTablesQuery } from './queries'
import { NO_SECTIONS, type SectionVisibility } from './sectionVisibility'
import {
  FILES_UNAVAILABLE_SUMMARY,
  agentsSummary,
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
  failedJobs: DataAppJob[]
}

export const useSectionSummaries = (
  api: ApiClient,
  app: DataAppDetail | undefined,
  visible: SectionVisibility = NO_SECTIONS,
): SectionSummaries => {
  const slug = app?.slug ?? ''
  const agents = useAgentAccessQuery(api, slug, visible.agents)
  const secrets = useSecretsQuery(api, slug, visible.settings)
  const jobs = useJobsQuery(api, slug, visible.jobs)
  const tables = useTablesQuery(api, slug, visible.tables)
  const files = useFilesQuery(api, slug, visible.files)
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
    failedJobs: failedJobs(jobList),
  }
}
