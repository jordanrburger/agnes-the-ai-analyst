import { useQuery } from '@tanstack/react-query'
import { PEOPLE_KEY, reportingLines } from './api'
import type { LinesNode, PeopleSearchRow } from './model'

const FIXING_BOUND = 2000

export interface FixingRows {
  rows: PeopleSearchRow[]
  reasons: ReadonlyMap<string, LinesNode>
  total: number
  truncated: boolean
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

const AT_ONCE = 3

export function useFixingRows({ enabled, unit }: { enabled: boolean; unit: string | undefined }) {
  return useQuery({
    queryKey: [...PEOPLE_KEY, 'fixing', unit ?? ''],
    enabled,
    queryFn: async (): Promise<FixingRows> => {
      const page = (offset: number) =>
        reportingLines({
          depth: 0,
          highlight: 'needs_fixing',
          reveal: true,
          ...(unit && { unit }),
          ...(offset > 0 && { revealOffset: offset }),
        })
      const head = await page(0)
      const total = head.highlight_total ?? 0
      const step = head.highlight_revealed ?? 0
      const offsets: number[] = []
      for (let offset = step; step > 0 && offset < Math.min(total, FIXING_BOUND); offset += step)
        offsets.push(offset)
      const pages = [head]
      for (let index = 0; index < offsets.length; index += AT_ONCE)
        pages.push(...(await Promise.all(offsets.slice(index, index + AT_ONCE).map(page))))
      const matched = new Map<string, LinesNode>()
      pages.forEach((answer) =>
        answer.nodes.forEach((node) => {
          if (node.highlight_match && node.kind === 'person') matched.set(node.id, node)
        }),
      )
      const revealed = pages.reduce((sum, answer) => sum + (answer.highlight_revealed ?? 0), 0)
      const nodes = [...matched.values()]
      const rows = nodes.map(rowOfNode)
      return {
        rows,
        reasons: new Map(
          nodes.map((node, index) => [(rows[index]?.email ?? '').toLowerCase(), node]),
        ),
        total,
        truncated: revealed < total,
      }
    },
  })
}
