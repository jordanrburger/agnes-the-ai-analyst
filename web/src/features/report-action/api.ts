import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ActionDeclaration = components['schemas']['ActionDeclaration']
export type ActionsList = components['schemas']['ActionsList']
export type ActionRun = components['schemas']['ActionRun']
export type PolicyTool = components['schemas']['PolicyTool']
export type ApprovalAnswer = components['schemas']['ApprovalAnswerOut']

export interface ActionEntity {
  artifactId: string
  version: number
  declared: boolean
  action: Pick<ActionDeclaration, 'id' | 'label'> & Partial<ActionDeclaration>
}

export interface FrozenInput {
  alias: string
  query: string
  row_count: number
  shown_rows: number
  truncated: boolean
  source_truncated?: boolean
  computed_at: string | null
  verification: { status: string; reason: string | null; metric_name: string | null } | null
}

export interface ExternalCall {
  approval_id: string
  state: string
  expires_at: string | null
  source: string | null
  tool: string | null
  arguments: Record<string, unknown> | null
  retired_reason: string | null
  resolved: boolean
}

export const reportActionKeys = {
  actions: (artifactId: string) => ['report-action', artifactId, 'actions'] as const,
  run: (artifactId: string, runId: string) => ['report-action', artifactId, 'run', runId] as const,
}

export function reportActionApi(api: ApiClient) {
  return {
    actions: (artifactId: string): Promise<ActionsList> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/actions', {
          params: { path: { artifact_id: artifactId } },
        }),
      ),
    prepare: (
      artifactId: string,
      actionId: string,
      version: number,
      results: Record<string, string>,
    ) =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/actions/{action_id}/prepare', {
          params: { path: { artifact_id: artifactId, action_id: actionId } },
          body: { expected_version: version, results },
        }),
      ),
    confirm: (artifactId: string, runId: string, payloadHash: string) =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/action-runs/{run_id}/confirm', {
          params: { path: { artifact_id: artifactId, run_id: runId } },
          body: { payload_hash: payloadHash },
        }),
      ),
    run: (artifactId: string, runId: string): Promise<ActionRun> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/action-runs/{run_id}', {
          params: { path: { artifact_id: artifactId, run_id: runId } },
        }),
      ),
    answer: (
      artifactId: string,
      runId: string,
      approvalId: string,
      decision: 'allow' | 'deny',
    ): Promise<ApprovalAnswer> =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/action-runs/{run_id}/approval', {
          params: { path: { artifact_id: artifactId, run_id: runId } },
          body: { approval_id: approvalId, decision },
        }),
      ),
  }
}

export function inputsOf(run: ActionRun): FrozenInput[] {
  return (run.inputs ?? []) as unknown as FrozenInput[]
}

export function approvalOf(run: ActionRun): ExternalCall | null {
  return (run.approval ?? null) as ExternalCall | null
}

export function resultsFromSearch(search: string): Record<string, string> {
  const out: Record<string, string> = {}
  new URLSearchParams(search).forEach((value, key) => {
    if (key.startsWith('r.') && Object.keys(out).length < 16) out[key.slice(2)] = value
  })
  return out
}

export const RUNNING = 'running'
export const RELEASED = ['failed', 'cancelled', 'expired']
