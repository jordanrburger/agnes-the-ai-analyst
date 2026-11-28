export const RUNS_PAGE = 50
export const APPROVALS_CAP = 200
export const TASKS_CAP = 200
export const LIST_KEY = ['workflows', 'list'] as const
export const BUILT_IN_JOBS_KEY = ['workflows', 'built-in-jobs'] as const
export const TEMPLATES_KEY = ['workflows', 'templates'] as const
export const DSL_KEY = (instance: boolean) => ['workflows', 'dsl', instance] as const
export const TEMPLATE_KEY = (id: string) => ['workflows', 'templates', id] as const
export const RECIPIENTS_PREVIEW_KEY = (id: string, step: string, version: number | null) =>
  ['workflows', id, 'recipients-preview', step, version] as const
export const SERVICE_APPS_KEY = ['workflows', 'service-apps'] as const
export const CONNECTION_TOOLS_KEY = (connection: string) =>
  ['workflows', 'connection-tools', connection] as const
export const APP_JOBS_KEY = (slug: string) => ['workflows', 'service-apps', slug, 'jobs'] as const
export const ALL_OF = (id: string) => ['workflows', id] as const
export const SHOW_KEY = (id: string) => ['workflows', id, 'show'] as const
export const VERSION_KEY = (id: string, version: number | null) =>
  ['workflows', id, 'version', version] as const
export const ACTIVATION_VERSION_KEY = (id: string, version: number | null) =>
  ['workflows', id, 'activation-version', version] as const
export const DEFINITION_KEY = (id: string, version: number | null) =>
  ['workflows', id, 'definition', version] as const
export const OLDER_KEY = (id: string, before: number | null) =>
  ['workflows', id, 'older', before] as const
export const READINESS_ALL = (id: string) => ['workflows', id, 'readiness'] as const
export const READINESS_KEY = (id: string, probe: boolean, version: number | null = null) =>
  ['workflows', id, 'readiness', probe, version] as const
export const CONSENTS_KEY = (id: string) => ['workflows', id, 'consents'] as const
export const DEPUTIES_KEY = (id: string) => ['workflows', id, 'deputies'] as const
export const EVENT_WEBHOOK_KEY = (id: string) => ['workflows', id, 'event-webhook'] as const
export const WEBHOOK_TRIGGER_KEY = (id: string) => ['workflows', id, 'webhook-trigger'] as const
export const RUNS_KEY = (id: string) => ['workflows', id, 'runs'] as const
export const RUNS_LIST_KEY = (id: string, filter: string) =>
  ['workflows', id, 'runs', 'list', filter] as const
export const RUNS_SUMMARY_KEY = (id: string, filter: string) =>
  ['workflows', id, 'runs', 'summary', filter] as const
export const NEWEST_RUN_KEY = (id: string, version: number) =>
  ['workflows', id, 'runs', 'newest', version] as const
export const RUN_KEY = (id: string, runId: string) => ['workflows', id, 'run', runId] as const
export const APPROVALS_KEY = (id: string) => ['workflows', id, 'approvals'] as const
export const TASKS_KEY = (id: string) => ['workflows', id, 'tasks'] as const
export const FORM_KEY = (id: string) => ['workflows', id, 'form'] as const
export const FORM_RUNS_KEY = (id: string) => ['workflows', id, 'form-runs'] as const
export const TASK_KEY = (taskId: string) => ['workflow-tasks', taskId] as const
export const CONSENT_REQUEST_KEY = (id: string) => ['workflow-consents', id] as const
export const APPROVAL_KEY = (approvalId: string) => ['workflow-approvals', approvalId] as const
