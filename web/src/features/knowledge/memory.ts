import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type KnowledgeMemoryItem = components['schemas']['KnowledgeMemoryItemOut']
export type KnowledgeMemoryList = components['schemas']['KnowledgeMemoryItemsOut']
export type MemoryRole = KnowledgeMemoryList['role']

export const MEMORY_QUERY_KEY = ['knowledge', 'memory', 'items'] as const

export const knowledgeMemoryApi = (api: ApiClient) => ({
  list: (): Promise<KnowledgeMemoryList> => unwrap(api.GET('/api/knowledge/memory-items')),
})
