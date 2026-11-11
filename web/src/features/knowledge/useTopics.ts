import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { decisionsApi } from '../decisions/api'
import { fromDecision } from './decisionGroups'
import { MEMORY_QUERY_KEY, knowledgeMemoryApi } from './memory'
import { fromMemoryItem } from './memoryGroups'
import { learnedChecksOn } from './learnedChecks'
import { decisionsAvailable } from './tabs'
import { assembleTopics, type Topic, type TopicShape } from './topics'
import { unwrap } from '../../api/errors'
import { useKnowledgeDefinitions } from './useDefinitions'

const STALE_MS = 60_000

export const TOPIC_DECISIONS_KEY = ['decisions', 'list', 'topics'] as const
export const TOPICS_KEY = ['knowledge', 'topics'] as const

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
  const shapes = useQuery({
    queryKey: TOPICS_KEY,
    queryFn: () =>
      unwrap(api.GET('/api/knowledge/topics')).then((body) => body.topics as TopicShape[]),
    staleTime: STALE_MS,
  })
  const viewerId = bootstrap.user.id
  const decisionRows = useMemo(
    () =>
      (decisions.data ?? [])
        .filter((d) => d.status === 'active' || d.status === 'pending')
        .map((d) => fromDecision(d, viewerId)),
    [decisions.data, viewerId],
  )
  const checks = learnedChecksOn(bootstrap)
  const memoryRows = useMemo(
    () => (memory.data?.items ?? []).map((item) => fromMemoryItem(item, { checks })),
    [memory.data, checks],
  )
  const topics = useMemo<Topic[]>(
    () =>
      assembleTopics(shapes.data ?? [], {
        definitions: defs.rows,
        decisions: decisionRows,
        memory: memoryRows,
      }),
    [shapes.data, defs.rows, decisionRows, memoryRows],
  )
  const pending =
    shapes.isPending ||
    defs.definitions.isPending ||
    memory.isPending ||
    (withDecisions && decisions.isPending)
  const failed = shapes.isError
  return {
    topics,
    pending,
    failed,
    retry: () => void shapes.refetch(),
    usedFor: defs.usedFor,
    definitionRows: defs.rows,
    decisionRows,
    memoryRows,
    memoryCount: memory.data?.items.length ?? 0,
    decisionCount: decisions.data?.length ?? 0,
    role: memory.data?.role ?? null,
  }
}
