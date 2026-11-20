import { useQuery } from '@tanstack/react-query'
import { PEOPLE_KEY, reportingLines } from './api'
import type { LinesNode, PeopleSearchRow } from './model'

const FIXING_BOUND = 2000

export interface FixingRows {
  rows: PeopleSearchRow[]
  reasons: ReadonlyMap<string, LinesNode>
}

export function rowOfNode(node: LinesNode): PeopleSearchRow {
  const email = node.email ?? node.id.slice('person:'.length)
  return {
    kind: 'person',
    key: email,
    name: node.name ?? null,
    email,
    user_id: null,
    in_directory: true,
    title: node.title ?? null,
    unit: node.unit ?? null,
    unit_path: null,
    manager: null,
    accountable: null,
    under: null,
    responsibilities: [],
    matched_responsibility: null,
    agent_count: 0,
    agent: null,
    status: node.status ?? 'active',
    not_reported_by: node.not_reported_by ?? null,
    not_reported_since: node.not_reported_since ?? null,
  }
}

export function useFixingRows({ enabled, unit }: { enabled: boolean; unit: string | undefined }) {
  return useQuery({
    queryKey: [...PEOPLE_KEY, 'fixing', unit ?? ''],
    enabled,
    queryFn: async (): Promise<FixingRows> => {
      const matched = new Map<string, LinesNode>()
      let offset = 0
      for (;;) {
        const page = await reportingLines({
          depth: 0,
          highlight: 'needs_fixing',
          reveal: true,
          ...(unit && { unit }),
          ...(offset > 0 && { revealOffset: offset }),
        })
        page.nodes.forEach((node) => {
          if (node.highlight_match && node.kind === 'person') matched.set(node.id, node)
        })
        const revealed = page.highlight_revealed ?? 0
        offset += revealed
        if (revealed === 0 || offset >= (page.highlight_total ?? 0) || matched.size >= FIXING_BOUND)
          break
      }
      const nodes = [...matched.values()]
      return {
        rows: nodes.map(rowOfNode),
        reasons: new Map(nodes.map((node) => [(node.email ?? '').toLowerCase(), node])),
      }
    },
  })
}
