export const DETAIL_QUERY_KEY = (slug: string) => ['data-app', slug]
export const LOGS_QUERY_KEY = (slug: string) => ['data-app-logs', slug]
export const USAGE_QUERY_KEY = (slug: string) => ['data-app-usage', slug]
export const QUERY_COST_QUERY_KEY = (slug: string, period: string) => [
  'data-app-query-cost',
  slug,
  period,
]
export const SECRETS_QUERY_KEY = (slug: string) => ['data-app-secrets', slug]
export const DEPLOYMENTS_QUERY_KEY = (slug: string) => ['data-app-deployments', slug]
export const DEPLOYMENT_DETAIL_QUERY_KEY = (slug: string, deploymentId: string) => [
  'data-app-deployment',
  slug,
  deploymentId,
]
export const TABLES_QUERY_KEY = (slug: string) => ['data-app-tables', slug]
export const JOBS_QUERY_KEY = (slug: string) => ['data-app-jobs', slug]
export const JOB_RUNS_QUERY_KEY = (slug: string, job: string) => ['data-app-job-runs', slug, job]
export const JOB_RUN_QUERY_KEY = (slug: string, job: string, runId: string) => [
  'data-app-job-run',
  slug,
  job,
  runId,
]
export const AGENT_ACCESS_QUERY_KEY = (slug: string) => ['data-app-agent-access', slug]
export const READINESS_QUERY_KEY = (slug: string) => ['data-app-readiness', slug]
export const FILES_QUERY_KEY = (slug: string) => ['data-app-files', slug]
export const COLLABORATORS_QUERY_KEY = (slug: string) => ['data-app-collaborators', slug]

export const SHARING_QUERY_KEYS = (slug: string) => [
  DETAIL_QUERY_KEY(slug),
  ['data-app-access', slug],
  ['data-app-panel', slug],
  COLLABORATORS_QUERY_KEY(slug),
  ['data-apps'],
]
export const SIGNALS_QUERY_KEY = (slug: string) => ['data-app-signals', slug]
