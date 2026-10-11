import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type CertificationRequestRow = components['schemas']['CertificationRequestAdmin']
export type CertificationSuggestions = components['schemas']['CertificationRequestSuggestions']
export type CertificationFiled = components['schemas']['CertificationRequestFiled']
export type ResolutionKind =
  components['schemas']['CertificationRequestResolveBody']['resolution_kind']

export interface FileBody {
  question: string
  metricId: string
  expected?: string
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
    file: (body: FileBody): Promise<CertificationFiled> =>
      unwrap(
        api.POST('/api/certification-requests', {
          body: {
            question: body.question,
            metric_id: body.metricId,
            example_expected_value: body.expected || undefined,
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
