import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AuthoringSuggestion, MiningRunResult, ResolveResult, SuggestionStatus } from './types'

export function studioSuggestionsApi(api: ApiClient) {
  return {
    list: (status: SuggestionStatus): Promise<AuthoringSuggestion[]> =>
      unwrap(
        api.GET('/api/admin/authoring-suggestions', {
          params: { query: { status } },
        }),
      ),
    approve: (id: string): Promise<ResolveResult> =>
      unwrap(
        api.POST('/api/admin/authoring-suggestions/{sid}/approve', {
          params: { path: { sid: id } },
          body: {},
        }),
      ),
    reject: (id: string): Promise<ResolveResult> =>
      unwrap(
        api.POST('/api/admin/authoring-suggestions/{sid}/reject', {
          params: { path: { sid: id } },
          body: {},
        }),
      ),
    runMining: (): Promise<MiningRunResult> => unwrap(api.POST('/api/admin/memory-mining/run')),
  }
}
