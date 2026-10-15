import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { BuilderLinkOption, BuilderTurnRequest } from '../../patterns'
import type { ApplyResult, ModelDraft, TurnResponse } from './draft'

function packageOption(row: Record<string, unknown>): BuilderLinkOption {
  const value = String(row.id ?? '')
  return { value, label: typeof row.name === 'string' && row.name ? row.name : value }
}

export function semanticModelBuilderApi(api: ApiClient) {
  return {
    turn: (request: BuilderTurnRequest<ModelDraft>, signal: AbortSignal): Promise<TurnResponse> =>
      unwrap(api.POST('/api/semantic-models/builder/turn', { body: request, signal })),
    apply: (document: string, description: string): Promise<ApplyResult> =>
      unwrap(api.POST('/api/semantic-models/apply', { body: { document, description } })),
    packages: (): Promise<BuilderLinkOption[]> =>
      unwrap(api.GET('/api/admin/data-packages', { params: { query: { limit: 5000 } } })).then(
        (rows) => rows.map(packageOption).filter((option) => option.value),
      ),
    linkPackage: (slug: string, packageId: string) =>
      unwrap(
        api.POST('/api/admin/semantic-models/{slug}/packages', {
          params: { path: { slug } },
          body: { package_id: packageId },
        }),
      ),
  }
}
