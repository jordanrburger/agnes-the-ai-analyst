import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type CertificationRequestRow = components['schemas']['CertificationRequestAdmin']
export type CertificationSuggestions = components['schemas']['CertificationRequestSuggestions']
export type CertificationFiled = components['schemas']['CertificationRequestFiled']
export type CertificationPrefill = components['schemas']['CertificationRequestPrefill']
export type ResolutionKind =
  components['schemas']['CertificationRequestResolveBody']['resolution_kind']

export interface FileOccurrence {
  artifactId: string
  versionNumber?: number | null
  queryName?: string | null
  resultId?: string | null
}

export interface FileBody {
  question: string
  metricId?: string
  certifiedQueryId?: string
  description?: string
  expected?: string
  occurrence?: FileOccurrence
}

export interface PrefillHints {
  artifact: string
  version?: number
  query?: string
  result?: string
}

export interface ResolveBody {
  kind: ResolutionKind
  ref?: string
  note?: string
}

export function certificationApi(api: ApiClient) {
  return {
    suggestions: (q: string): Promise<CertificationSuggestions> =>
      unwrap(api.GET('/api/certification-requests/suggestions', { params: { query: { q } } })),
    prefill: (hints: PrefillHints): Promise<CertificationPrefill> =>
      unwrap(api.GET('/api/certification-requests/prefill', { params: { query: hints } })),
    file: (body: FileBody): Promise<CertificationFiled> =>
      unwrap(
        api.POST('/api/certification-requests', {
          body: {
            question: body.question,
            metric_id: body.metricId || undefined,
            certified_query_id: body.certifiedQueryId || undefined,
            proposed_metric_description: body.description || undefined,
            example_expected_value: body.expected || undefined,
            occurrence: body.occurrence
              ? {
                  artifact_id: body.occurrence.artifactId,
                  version_number: body.occurrence.versionNumber ?? undefined,
                  query_name: body.occurrence.queryName ?? undefined,
                  result_id: body.occurrence.resultId ?? undefined,
                }
              : undefined,
          },
        }),
      ),
    list: async (): Promise<CertificationRequestRow[]> => {
      const result = await unwrap(
        api.GET('/api/admin/certification-requests', { params: { query: { status: 'open' } } }),
      )
      return result.items
    },
    resolve: (id: string, body: ResolveBody): Promise<CertificationRequestRow> =>
      unwrap(
        api.POST('/api/admin/certification-requests/{request_id}/resolve', {
          params: { path: { request_id: id } },
          body: {
            resolution_kind: body.kind,
            resolution_ref: body.ref || undefined,
            resolution_note: body.note || undefined,
          },
        }),
      ),
  }
}
