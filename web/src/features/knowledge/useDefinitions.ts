import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import { semanticLayerApi } from '../semantic-layer/api'
import {
  DEFINITION_KEYS,
  buildModelIndex,
  definitionKey,
  foldGlossary,
  loadDefinitions,
  withModels,
  type DefinitionRow,
  type PackageRef,
} from './definitions'

const STALE_MS = 5 * 60_000

export function definitionsAvailability(bootstrap: Pick<Bootstrap, 'switches'>) {
  return { certified_queries: bootstrap.switches?.metric_governance === true }
}

export function useKnowledgeDefinitions(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches'>,
  usage = false,
) {
  const on = definitionsAvailability(bootstrap)
  const definitions = useQuery({
    queryKey: DEFINITION_KEYS.all(on),
    queryFn: () => loadDefinitions(api, on),
    staleTime: STALE_MS,
  })
  const models = useQuery({
    queryKey: ['knowledge', 'models'],
    queryFn: () => semanticLayerApi(api).list(),
    staleTime: STALE_MS,
  })
  const usageQuery = useQuery({
    queryKey: ['knowledge', 'definition-usage'] as const,
    queryFn: () => unwrap(api.GET('/api/knowledge/definition-usage')),
    enabled: usage,
    staleTime: STALE_MS,
  })
  const rows = useMemo<DefinitionRow[]>(
    () => foldGlossary(withModels(definitions.data?.rows ?? [], buildModelIndex(models.data))),
    [definitions.data, models.data],
  )
  const usedIn = useMemo(
    () =>
      new Map<string, PackageRef[]>(
        Object.entries(usageQuery.data?.usage ?? {}).map(([key, list]) => [
          key,
          list.map((p) => ({
            slug: p.slug,
            name: p.name,
            href: `/catalog/p/${encodeURIComponent(p.slug)}`,
          })),
        ]),
      ),
    [usageQuery.data],
  )
  const usedFor = (row: DefinitionRow): PackageRef[] => {
    const merged = [
      ...(usedIn.get(row.key) ?? []),
      ...(row.glossary ? (usedIn.get(definitionKey('term', row.glossary.id)) ?? []) : []),
    ]
    return [...new Map(merged.map((p) => [p.slug, p])).values()]
  }
  const usagePending = usage && usageQuery.isPending
  return { definitions, models, rows, usedFor, usagePending }
}
