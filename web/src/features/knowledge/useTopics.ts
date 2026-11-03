import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { decisionsApi } from '../decisions/api'
import { fromDecision } from './decisionGroups'
import { MEMORY_QUERY_KEY, knowledgeMemoryApi } from './memory'
import { fromMemoryItem } from './memoryGroups'
import { decisionsAvailable } from './tabs'
import { buildTopics, type Topic, type TopicArea } from './topics'
import { unwrap } from '../../api/errors'
import { useKnowledgeDefinitions } from './useDefinitions'

const STALE_MS = 60_000

export const TOPIC_DECISIONS_KEY = ['decisions', 'list', 'topics'] as const

export function useTopics(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>,
  usage = false,
) {
  const defs = useKnowledgeDefinitions(api, bootstrap, usage)
  const withDecisions = decisionsAvailable(bootstrap)
  const decisions = useQuery({
    queryKey: TOPIC_DECISIONS_KEY,
    queryFn: () => decisionsApi(api).listAll({ status: 'all' }),
    enabled: withDecisions,
    staleTime: STALE_MS,
  })
  const memory = useQuery({
    queryKey: MEMORY_QUERY_KEY,
    queryFn: () => knowledgeMemoryApi(api).list(),
    staleTime: STALE_MS,
  })
  const areas = useQuery({
    queryKey: ['memory', 'domains', 'topics'],
    queryFn: () =>
      unwrap(api.GET('/api/memory/domains')).then(
        (body) => ((body as { domains?: TopicArea[] }).domains ?? []) as TopicArea[],
      ),
    staleTime: STALE_MS,
  })
  const viewerId = bootstrap.user.id
  const topics = useMemo<Topic[]>(
    () =>
      buildTopics({
        definitions: defs.rows,
        decisions: (decisions.data ?? [])
          .filter((d) => d.status === 'active' || d.status === 'pending')
          .map((d) => fromDecision(d, viewerId)),
        memory: (memory.data?.items ?? []).map(fromMemoryItem),
        areas: areas.data ?? [],
      }),
    [defs.rows, decisions.data, memory.data, areas.data, viewerId],
  )
  const pending =
    defs.definitions.isPending || memory.isPending || (withDecisions && decisions.isPending)
  const failed = defs.definitions.isError && memory.isError
  return {
    topics,
    pending,
    failed,
    usedFor: defs.usedFor,
    definitionRows: defs.rows,
    memoryCount: memory.data?.items.length ?? 0,
    decisionCount: decisions.data?.length ?? 0,
    role: memory.data?.role ?? null,
  }
}
