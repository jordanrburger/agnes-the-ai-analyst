import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ActionDeclaration = components['schemas']['ActionDeclaration']
export type ActionsList = components['schemas']['ActionsList']
export type ActionPreview = components['schemas']['ActionPreview']
export type ActionRun = components['schemas']['ActionRun']

export interface ActionEntity {
  artifactId: string
  version: number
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
  verification: {
    status: string
    reason: string | null
    metric_name: string | null
    missing_columns?: Record<string, string[]> | null
  } | null
}

export const reportActionKeys = {
  actions: (artifactId: string) => ['report-action', artifactId, 'actions'] as const,
  preview: (artifactId: string, actionId: string, previewId: string) =>
    ['report-action', artifactId, actionId, 'preview', previewId] as const,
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
    ): Promise<ActionPreview> =>
      unwrap(
        api.POST('/api/artifacts/{artifact_id}/actions/{action_id}/prepare', {
          params: { path: { artifact_id: artifactId, action_id: actionId } },
          body: { expected_version: version, results },
        }),
      ),
    run: (artifactId: string, runId: string): Promise<ActionRun> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/action-runs/{run_id}', {
          params: { path: { artifact_id: artifactId, run_id: runId } },
        }),
      ),
    preview: (artifactId: string, actionId: string, previewId: string): Promise<ActionPreview> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id}', {
          params: {
            path: { artifact_id: artifactId, action_id: actionId, preview_id: previewId },
          },
        }),
      ),
  }
}

export function inputsOf(preview: ActionPreview): FrozenInput[] {
  return preview.inputs as unknown as FrozenInput[]
}

export function chatHref(preview: ActionPreview): string {
  const params = new URLSearchParams({
    artifact: preview.artifact_id,
    action: preview.action_id,
    action_preview: preview.id,
  })
  return `/chat?${params.toString()}`
}

export function resultsFromSearch(search: string): Record<string, string> {
  const out: Record<string, string> = {}
  new URLSearchParams(search).forEach((value, key) => {
    if (key.startsWith('r.') && Object.keys(out).length < 16) out[key.slice(2)] = value
  })
  return out
}
