import { useQueries } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { bindingEntries, type BindingEntry } from './editor/BindingsSection'
import type { Definition } from './types'

export type BoundNames = ReadonlyMap<string, string>

const NAMED_KINDS: ReadonlySet<string> = new Set(['artifact', 'collection'])
const NO_NAMES: BoundNames = new Map()

export function boundName(names: BoundNames, entry: Pick<BindingEntry, 'kind' | 'value'>): string {
  return names.get(`${entry.kind}:${entry.value}`) ?? entry.value
}

export function useBoundNames(
  api: ApiClient,
  definition: Definition | null | undefined,
): BoundNames {
  const client = useMemo(() => workflowsApi(api), [api])
  const wanted = useMemo(
    () =>
      bindingEntries(definition).filter(
        (entry) => NAMED_KINDS.has(entry.kind) && entry.value !== '',
      ),
    [definition],
  )
  const names = useQueries({
    queries: wanted.map((entry) => ({
      queryKey: [entry.kind === 'artifact' ? 'artifacts' : 'collections', entry.value, 'name'],
      queryFn: () =>
        entry.kind === 'artifact'
          ? client.artifactTitle(entry.value)
          : client.collectionName(entry.value),
      staleTime: 60_000,
      retry: false,
    })),
    combine: (results) => results.map((result) => result.data ?? '').join('\n'),
  })
  return useMemo(() => {
    const found = names.split('\n')
    const out = new Map<string, string>()
    wanted.forEach((entry, index) => {
      const name = found[index]
      if (name) out.set(`${entry.kind}:${entry.value}`, name)
    })
    return out.size > 0 ? out : NO_NAMES
  }, [wanted, names])
}
