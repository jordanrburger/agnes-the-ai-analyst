import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type RepositoryStatus = components['schemas']['RepositoryStatus']
export type SharesResponse = components['schemas']['SharesResponse']
export type Share = components['schemas']['Share']
export type SharePrincipal = components['schemas']['SharePrincipal']
export type ShareStop = components['schemas']['ShareStop']
export type ShareRead = components['schemas']['ShareRead']
export type ShareReadsResponse = components['schemas']['ShareReadsResponse']

export const repositoryKeys = {
  status: ['me', 'knowledge-repository'] as const,
  shares: ['me', 'knowledge-repository', 'shares'] as const,
  reads: ['me', 'knowledge-repository', 'share-reads'] as const,
}

export function knowledgeRepositoryApi(api: ApiClient) {
  return {
    status: () => unwrap(api.GET('/api/me/knowledge-repository')),
    shares: () => unwrap(api.GET('/api/v1/me/knowledge-repository/shares')),
    reads: () =>
      unwrap(
        api.GET('/api/v1/me/knowledge-repository/share-reads', {
          params: { query: { limit: 200 } },
        }),
      ),
    stop: (glob: string, person: string | null) =>
      unwrap(
        api.POST('/api/v1/me/knowledge-repository/shares/stop', {
          body: { glob, person, write_back: true },
        }),
      ),
  }
}

export type KnowledgeRepositoryApi = ReturnType<typeof knowledgeRepositoryApi>
