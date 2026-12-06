import type { ApiClient } from '../../api/client'
import { irreversible, unwrap } from '../../api/errors'
import { APPROVALS_CAP, RUNS_PAGE, TASKS_CAP } from './keys'
import { serviceAppsOf, type ServiceApp } from './instanceJob'
import type { RunQuery } from './runsFilter'
import type {
  AppJob,
  ConnectionToolsView,
  BuiltInJobs,
  EditPreview,
  EditPreviewRequest,
  EventWebhook,
  EventWebhookSecret,
  FormReceipt,
  FormSubmitted,
  WebhookTrigger,
  WebhookTriggerArm,
  WebhookTriggerSecret,
  WorkflowActivation,
  WorkflowAskLenders,
  WorkflowConsent,
  WorkflowConsentRequest,
  WorkflowDeputies,
  WorkflowDeputy,
  WorkflowForm,
  WorkflowHandover,
  WorkflowApproval,
  ApprovalAnswer,
  WorkflowApprovalDecision,
  WorkflowApprovalDetail,
  WorkflowTask,
  WorkflowTaskAnswered,
  WorkflowListItem,
  WorkflowPause,
  NextSchedule,
  WorkflowRun,
  WorkflowRunCancel,
  WorkflowRerun,
  WorkflowRunDetail,
  RunsSummary,
  WorkflowReadiness,
  WorkflowReconcile,
  WorkflowReconcileOutcome,
  WorkflowRestored,
  WorkflowSaved,
  WorkflowShow,
  WorkflowValidation,
  WorkflowJobGranted,
  WorkflowTemplateDetail,
  WorkflowTemplateList,
  RecipientsPreview,
  WorkflowDsl,
} from './types'

export interface WorkflowList {
  rows: WorkflowListItem[]
  truncated: boolean
  spacesEnabled: boolean
}

export interface RunsPage {
  rows: WorkflowRun[]
  schedule: NextSchedule | null
}

export interface PersonMatch {
  user_id: string
  email: string
  name?: string | null
}

export function workflowsApi(api: ApiClient) {
  return {
    templates: (): Promise<WorkflowTemplateList> => unwrap(api.GET('/api/workflows/templates')),
    template: (id: string): Promise<WorkflowTemplateDetail> =>
      unwrap(
        api.GET('/api/workflows/templates/{template_id}', {
          params: { path: { template_id: id } },
        }),
      ),
    recipientsPreview: (
      id: string,
      step: string,
      version: number | null,
    ): Promise<RecipientsPreview> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/recipients-preview', {
          params: { path: { artifact_id: id } },
          body: { step, ...(version ? { version } : {}) },
        }),
      ),
    list: async (): Promise<WorkflowList> => {
      const { data, truncated, spaces_enabled } = await unwrap(api.GET('/api/workflows'))
      return { rows: data, truncated: truncated === true, spacesEnabled: spaces_enabled === true }
    },
    builtInJobs: async (): Promise<BuiltInJobs> => unwrap(api.GET('/api/admin/scheduler/jobs')),
    show: (id: string, version?: number | null, before?: number | null): Promise<WorkflowShow> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}', {
          params: {
            path: { artifact_id: id } as never,
            query: {
              ...(version ? { version } : {}),
              ...(before ? { versions_before: before } : {}),
            },
          },
        }),
      ),
    readiness: (
      id: string,
      probe: boolean,
      version: number | null = null,
      acknowledged: string[] = [],
      impact = false,
    ): Promise<WorkflowReadiness> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/readiness', {
          params: {
            path: { artifact_id: id },
            query: {
              probe,
              ...(impact ? { impact } : {}),
              ...(version ? { version } : {}),
              ...(acknowledged.length > 0 ? { acknowledged } : {}),
            },
          },
        }),
      ),
    validate: (yaml: string, instance: boolean): Promise<WorkflowValidation> =>
      unwrap(api.POST('/api/workflows/validate', { body: { yaml, instance } })),
    create: (yaml: string, title: string | null, instance = false): Promise<WorkflowSaved> =>
      unwrap(
        api.POST('/api/workflows', {
          body: { yaml, instance, ...(title ? { title } : {}) },
        }),
      ),
    grantJob: (id: string, app: string, job: string): Promise<WorkflowJobGranted> =>
      unwrap(
        api.PUT('/api/workflows/{artifact_id}/job-grant', {
          params: { path: { artifact_id: id } },
          body: { app, job },
        }),
      ),
    revokeJob: (id: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/job-grant', {
          params: { path: { artifact_id: id } },
        }),
      ),
    serviceApps: async (): Promise<ServiceApp[]> =>
      serviceAppsOf(
        await unwrap(
          api.GET('/api/data-apps', { params: { query: { view: 'instance', kind: 'hosted' } } }),
        ),
      ),
    appJobs: async (slug: string): Promise<AppJob[]> =>
      (await unwrap(api.GET('/api/data-apps/{slug}/jobs', { params: { path: { slug } } }))).data,
    saveVersion: (
      id: string,
      yaml: string,
      base: number,
      note?: string | null,
    ): Promise<WorkflowSaved> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/versions', {
          params: { path: { artifact_id: id } },
          body: { yaml, base_version: base, instance: false, ...(note ? { note } : {}) },
        }),
      ),
    connectionTools: (connection: string): Promise<ConnectionToolsView> =>
      unwrap(
        api.GET('/api/workflows/connection-tools', {
          params: { query: { connection, probe: true } },
        }),
      ),
    dsl: (instance = false): Promise<WorkflowDsl> =>
      unwrap(api.GET('/api/workflows/dsl', { params: { query: instance ? { instance } : {} } })),
    previewEdits: (id: string, body: EditPreviewRequest): Promise<EditPreview> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/edits/preview', {
          params: { path: { artifact_id: id } },
          body,
        }),
      ),
    restore: (id: string, version: number, base: number): Promise<WorkflowRestored> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/versions/{version}/restore', {
          params: { path: { artifact_id: id, version } },
          body: { base_version: base },
        }),
      ),
    activate: (
      id: string,
      version: number,
      acknowledged: string[],
      note: string,
      expectedActive: string | null,
      jobGrant?: { app: string; job: string },
    ): Promise<WorkflowActivation> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/activation', {
          params: { path: { artifact_id: id } },
          body: {
            version,
            acknowledged,
            note,
            expected_active_activation_id: expectedActive,
            ...(jobGrant ? { job_grant: jobGrant } : {}),
          },
        }),
      ),
    deactivate: (id: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/activation', {
          params: { path: { artifact_id: id } },
        }),
      ),
    pause: (id: string): Promise<WorkflowPause> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/pause', { params: { path: { artifact_id: id } } }),
      ),
    resume: (id: string): Promise<WorkflowPause> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/resume', { params: { path: { artifact_id: id } } }),
      ),
    consents: async (id: string): Promise<WorkflowConsent[]> =>
      (
        await unwrap(
          api.GET('/api/workflows/{artifact_id}/consents', {
            params: { path: { artifact_id: id } },
          }),
        )
      ).data,
    grantConsent: (
      id: string,
      body: { connection: string; operations: string[]; resources?: string[] | null },
    ): Promise<WorkflowConsent> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/consents', {
          params: { path: { artifact_id: id } },
          body: { ...body, succession_allowed: false },
        }),
      ),
    revokeConsent: (id: string, consentId: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/consents/{consent_id}', {
          params: { path: { artifact_id: id, consent_id: consentId } },
        }),
      ),
    askLenders: (id: string, version: number | null): Promise<WorkflowAskLenders> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/consent-asks', {
          params: { path: { artifact_id: id } },
          body: { version },
        }),
      ),
    consentRequest: (id: string): Promise<WorkflowConsentRequest> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/consent-request', {
          params: { path: { artifact_id: id } },
        }),
      ),
    deputies: (id: string): Promise<WorkflowDeputies> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/deputies', { params: { path: { artifact_id: id } } }),
      ),
    setDeputy: (id: string, deputyId: string, endsAt: string): Promise<WorkflowDeputy> =>
      unwrap(
        api.PUT('/api/workflows/{artifact_id}/deputies/{deputy_user_id}', {
          params: { path: { artifact_id: id, deputy_user_id: deputyId } },
          body: { ends_at: endsAt },
        }),
      ),
    removeDeputy: (id: string, deputyId: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/deputies/{deputy_user_id}', {
          params: { path: { artifact_id: id, deputy_user_id: deputyId } },
        }),
      ),
    artifactTitle: async (id: string): Promise<string | null> => {
      const artifact = (await unwrap(
        api.GET('/api/artifacts/{artifact_id}', { params: { path: { artifact_id: id } } }),
      )) as { title?: unknown }
      return typeof artifact.title === 'string' && artifact.title ? artifact.title : null
    },
    collectionName: async (id: string): Promise<string | null> => {
      const collection = (await unwrap(
        api.GET('/api/collections/{collection_id}', {
          params: { path: { collection_id: id } },
        }),
      )) as { name?: unknown }
      return typeof collection.name === 'string' && collection.name ? collection.name : null
    },
    eventWebhook: (id: string): Promise<EventWebhook> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/event-webhook', {
          params: { path: { artifact_id: id } },
        }),
      ),
    setEventWebhook: (id: string, url: string): Promise<EventWebhookSecret> =>
      unwrap(
        api.PUT('/api/workflows/{artifact_id}/event-webhook', {
          params: { path: { artifact_id: id } },
          body: { url },
        }),
      ),
    removeEventWebhook: (id: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/event-webhook', {
          params: { path: { artifact_id: id } },
        }),
      ),
    rotateEventWebhookSecret: (id: string): Promise<EventWebhookSecret> =>
      irreversible(
        api.POST('/api/workflows/{artifact_id}/event-webhook/rotate-secret', {
          params: { path: { artifact_id: id } },
        }),
      ),
    reenableEventWebhook: (id: string): Promise<EventWebhook> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/event-webhook/reenable', {
          params: { path: { artifact_id: id } },
        }),
      ),
    webhookTrigger: (id: string): Promise<WebhookTrigger> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/webhook-trigger', {
          params: { path: { artifact_id: id } },
        }),
      ),
    armWebhookTrigger: (id: string, arm: WebhookTriggerArm): Promise<WebhookTriggerSecret> =>
      unwrap(
        api.PUT('/api/workflows/{artifact_id}/webhook-trigger', {
          params: { path: { artifact_id: id } },
          body: arm,
        }),
      ),
    rotateWebhookTriggerSecret: (
      id: string,
      secret: string | null,
    ): Promise<WebhookTriggerSecret> =>
      irreversible(
        api.POST('/api/workflows/{artifact_id}/webhook-trigger/rotate-secret', {
          params: { path: { artifact_id: id } },
          body: { secret },
        }),
      ),
    disarmWebhookTrigger: (id: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/webhook-trigger', {
          params: { path: { artifact_id: id } },
        }),
      ),
    handover: (id: string, newOwner: string): Promise<WorkflowHandover> =>
      irreversible(
        api.POST('/api/workflows/{artifact_id}/handover', {
          params: { path: { artifact_id: id } },
          body: { new_owner_user_id: newOwner },
        }),
      ),
    runs: async (id: string, before?: string, filter?: RunQuery | null): Promise<WorkflowRun[]> =>
      (
        await unwrap(
          api.GET('/api/workflows/{artifact_id}/runs', {
            params: {
              path: { artifact_id: id },
              query: { limit: RUNS_PAGE, ...(before ? { before } : {}), ...filter },
            },
          }),
        )
      ).data,
    recentRuns: async (id: string, count: number): Promise<WorkflowRun[]> => {
      const read = async (mode?: 'live'): Promise<WorkflowRun[]> =>
        (
          await unwrap(
            api.GET('/api/workflows/{artifact_id}/runs', {
              params: {
                path: { artifact_id: id },
                query: { limit: count, ...(mode ? { mode } : {}) },
              },
            }),
          )
        ).data
      const live = await read('live')
      return live.length > 0 ? live : read()
    },
    runsPage: async (id: string, filter?: RunQuery | null): Promise<RunsPage> => {
      const page = await unwrap(
        api.GET('/api/workflows/{artifact_id}/runs', {
          params: {
            path: { artifact_id: id },
            query: { limit: RUNS_PAGE, ...filter },
          },
        }),
      )
      return { rows: page.data, schedule: page.next_schedule ?? null }
    },
    newestRunOfVersion: async (id: string, version: number): Promise<WorkflowRun | null> => {
      const page = await unwrap(
        api.GET('/api/workflows/{artifact_id}/runs', {
          params: { path: { artifact_id: id }, query: { limit: 1, definition_version: version } },
        }),
      )
      return page.data[0] ?? null
    },
    runsSummary: (id: string, filter: RunQuery): Promise<RunsSummary> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/runs/summary', {
          params: { path: { artifact_id: id }, query: filter },
        }),
      ),
    startRun: (
      id: string,
      idempotencyKey: string,
      expectedActivationId?: string,
    ): Promise<WorkflowRun> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/runs', {
          params: { path: { artifact_id: id } as never },
          body: {
            idempotency_key: idempotencyKey,
            ...(expectedActivationId ? { expected_activation_id: expectedActivationId } : {}),
          },
        }),
      ),
    form: (id: string): Promise<WorkflowForm> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/form', {
          params: { path: { artifact_id: id } as never },
        }),
      ),
    formRuns: async (id: string): Promise<FormReceipt[]> =>
      (
        await unwrap(
          api.GET('/api/workflows/{artifact_id}/form-runs', {
            params: { path: { artifact_id: id } as never },
          }),
        )
      ).data,
    submitForm: (
      id: string,
      body: { activation_id: string; input: Record<string, unknown>; idempotency_key: string },
    ): Promise<FormSubmitted> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/form-runs', {
          params: { path: { artifact_id: id } as never },
          body,
        }),
      ),
    run: (runId: string): Promise<WorkflowRunDetail> =>
      unwrap(api.GET('/api/workflow-runs/{run_id}', { params: { path: { run_id: runId } } })),
    cancelRun: (runId: string): Promise<WorkflowRunCancel> =>
      irreversible(
        api.POST('/api/workflow-runs/{run_id}/cancel', { params: { path: { run_id: runId } } }),
      ),
    rerunRun: (runId: string): Promise<WorkflowRerun> =>
      unwrap(
        api.POST('/api/workflow-runs/{run_id}/rerun', { params: { path: { run_id: runId } } }),
      ),
    reconcileInvocation: (
      runId: string,
      invocationId: string,
      outcome: WorkflowReconcileOutcome,
    ): Promise<WorkflowReconcile> =>
      irreversible(
        api.POST('/api/workflow-runs/{run_id}/invocations/{invocation_id}/reconcile', {
          params: { path: { run_id: runId, invocation_id: invocationId } },
          body: { outcome },
        }),
      ),
    startTestRun: (
      id: string,
      from?: { fromStep: string; seedRunId: string },
      input?: Record<string, unknown>,
      idempotencyKey?: string,
      expectedActivationId?: string,
    ): Promise<WorkflowRun> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/test-runs', {
          params: { path: { artifact_id: id } as never },
          body: {
            ...(from ? { from_step: from.fromStep, seed_run_id: from.seedRunId } : {}),
            ...(input ? { input } : {}),
            ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}),
            ...(expectedActivationId ? { expected_activation_id: expectedActivationId } : {}),
          },
        }),
      ),
    startVersionTest: (
      id: string,
      version: number,
      input?: Record<string, unknown>,
    ): Promise<WorkflowRun> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/test-runs', {
          params: { path: { artifact_id: id } as never },
          body: { version, ...(input ? { input } : {}) },
        }),
      ),
    startReplay: (
      id: string,
      runId: string,
      expectedActivationId: string | null | undefined,
    ): Promise<WorkflowRun> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/test-runs', {
          params: { path: { artifact_id: id } as never },
          body: {
            replay_run_id: runId,
            ...(expectedActivationId ? { expected_activation_id: expectedActivationId } : {}),
          },
        }),
      ),
    approvals: async (id?: string): Promise<WorkflowApproval[]> =>
      (
        await unwrap(
          api.GET('/api/workflow-approvals', {
            params: { query: { limit: APPROVALS_CAP, ...(id ? { artifact_id: id } : {}) } },
          }),
        )
      ).data,
    approval: (approvalId: string): Promise<WorkflowApprovalDetail> =>
      unwrap(
        api.GET('/api/workflow-approvals/{approval_id}', {
          params: { path: { approval_id: approvalId } },
        }),
      ),
    decideApproval: (
      approvalId: string,
      decision: ApprovalAnswer,
      payloadHash: string,
      reason?: string,
    ): Promise<WorkflowApprovalDecision> =>
      unwrap(
        api.POST('/api/workflow-approvals/{approval_id}/decision', {
          params: { path: { approval_id: approvalId } },
          body: { decision, payload_hash: payloadHash, ...(reason ? { reason } : {}) },
        }),
      ),
    tasks: async (id?: string, q?: string): Promise<WorkflowTask[]> =>
      (
        await unwrap(
          api.GET('/api/workflow-tasks', {
            params: {
              query: { limit: TASKS_CAP, ...(id ? { artifact_id: id } : {}), ...(q ? { q } : {}) },
            },
          }),
        )
      ).data,
    task: (taskId: string): Promise<WorkflowTask> =>
      unwrap(api.GET('/api/workflow-tasks/{task_id}', { params: { path: { task_id: taskId } } })),
    answerTask: (taskId: string, answer: Record<string, unknown>): Promise<WorkflowTaskAnswered> =>
      unwrap(
        api.POST('/api/workflow-tasks/{task_id}/answer', {
          params: { path: { task_id: taskId } },
          body: { answer },
        }),
      ),
    people: async (term: string): Promise<PersonMatch[]> =>
      (await unwrap(api.GET('/api/artifacts/people', { params: { query: { q: term } } }))).data ??
      [],
  }
}

export type WorkflowsApi = ReturnType<typeof workflowsApi>
