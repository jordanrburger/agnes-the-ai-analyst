import { useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { decisionsApi } from '../decisions/api'
import { decisionRequestsApi, listVisibleRequests } from '../decisions/requests'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { DEFINITION_KEYS, definitionSearchText, loadDefinitions } from './definitions'
import { MEMORY_QUERY_KEY, knowledgeMemoryApi } from './memory'
import { definitionsAvailability } from './useDefinitions'
import { decisionsAvailable, knowledgeOn, type KnowledgeTabId } from './tabs'

const STALE_MS = 5 * 60_000

export type KnowledgeNeeds = Partial<Record<KnowledgeTabId, number>>

export function useKnowledgeData() {
  const router = useRouter()
  const context = router.options.context as { bootstrap?: Bootstrap; api?: ApiClient } | undefined
  const bootstrap = context?.bootstrap
  const api = context?.api
  const on = knowledgeOn(bootstrap) && api !== undefined
  const userId = bootstrap?.user.id ?? null
  const available = definitionsAvailability({ switches: bootstrap?.switches })

  const definitions = useQuery({
    queryKey: DEFINITION_KEYS.all(available),
    queryFn: () => loadDefinitions(api!, available),
    staleTime: STALE_MS,
    enabled: on,
  })
  const memory = useQuery({
    queryKey: MEMORY_QUERY_KEY,
    queryFn: () => knowledgeMemoryApi(api!).list(),
    staleTime: STALE_MS,
    enabled: on,
  })
  const withDecisions = on && decisionsAvailable(bootstrap)
  const pending = useQuery({
    queryKey: ['decisions', 'needs', 'pending'],
    queryFn: async () => {
      const client = decisionsApi(api!)
      const first = await client.list({ status: 'pending' })
      if (!first.has_more) return first
      return { ...first, items: await client.listAll({ status: 'pending' }), has_more: false }
    },
    staleTime: STALE_MS,
    enabled: withDecisions,
  })
  const domainIds = pending.data?.decision_domain_ids
  const scope = domainIds === null ? 'all' : domainIds && domainIds.length > 0 ? 'routed' : null
  const requests = useQuery({
    queryKey: ['decision-requests', 'needs', scope],
    queryFn: () =>
      listVisibleRequests(decisionRequestsApi(api!), [scope!], ['open', 'draft'], undefined),
    staleTime: STALE_MS,
    enabled: withDecisions && scope !== null,
  })

  return { api, userId, bootstrap, definitions, memory, pending, requests, withDecisions }
}

export function useKnowledgeNeeds(): KnowledgeNeeds {
  const { userId, definitions, memory, pending, requests } = useKnowledgeData()
  const needs: KnowledgeNeeds = {}
  if (definitions.data && userId) {
    needs.definitions = definitions.data.rows.filter(
      (row) =>
        row.ownerId === userId && (row.review === 'not_reviewed' || row.review === 'out_of_date'),
    ).length
  }
  if (memory.data) {
    needs.memory = memory.data.items.filter(
      (item) => item.needs_action && item.state === 'active' && !item.dismissed,
    ).length
  }
  if (pending.data) {
    const decisions = pending.data.items.filter(
      (row) => row.status === 'pending' && row.can_confirm,
    ).length
    const asked = (requests.data ?? []).filter(
      (row) => row.status === 'open' && row.can_decide,
    ).length
    needs.decisions = decisions + asked
  }
  return needs
}

export function firstTabWithNeeds(
  needs: KnowledgeNeeds,
  tabs: readonly KnowledgeTabId[],
): KnowledgeTabId {
  return tabs.find((tab) => (needs[tab] ?? 0) > 0) ?? 'definitions'
}

export function useKnowledgeMatches(q: string): KnowledgeNeeds | null {
  const term = q.trim()
  const { api, definitions, memory, requests, withDecisions } = useKnowledgeData()
  const found = useQuery({
    queryKey: ['decisions', 'matches', term],
    queryFn: () => decisionsApi(api!).list({ status: 'all', q: term }),
    staleTime: STALE_MS,
    enabled: withDecisions && term !== '',
  })
  if (term === '') return null
  const matches: KnowledgeNeeds = {}
  if (definitions.data) {
    matches.definitions = definitions.data.rows.filter((row) =>
      matchesAllTerms(definitionSearchText(row), term),
    ).length
  }
  if (memory.data) {
    matches.memory = memory.data.items.filter((item) =>
      matchesAllTerms([item.title, item.statement, ...item.domain_names], term),
    ).length
  }
  if (found.data) {
    matches.decisions =
      found.data.items.length +
      (requests.data ?? []).filter((row) =>
        matchesAllTerms([row.question, row.context ?? ''], term),
      ).length
  }
  return matches
}
