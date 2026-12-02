import { useQuery } from '@tanstack/react-query'
import { PEOPLE_KEY, reportingLines } from './api'
import type { LinesNode, PeopleSearchRow } from './model'

const FIXING_BOUND = 2000

const AGENT_PREFIX = 'agent:'

export interface FixingRows {
  rows: PeopleSearchRow[]
  reasons: ReadonlyMap<string, LinesNode>
  total: number
  truncated: boolean
}

export const rowReasonKey = (row: Pick<PeopleSearchRow, 'kind' | 'key'>): string =>
  `${row.kind}:${row.key.toLowerCase()}`

function rowOfAgent(node: LinesNode): PeopleSearchRow {
  return {
    kind: 'agent',
    key: node.id.slice(AGENT_PREFIX.length),
    name: node.name ?? null,
    email: null,
    user_id: null,
    in_directory: true,
    title: node.title ?? null,
    unit: node.unit ?? null,
    unit_path: node.unit_path ?? null,
    manager: null,
    accountable: node.agent?.accountable
      ? {
          email: node.agent.accountable.email,
          name: node.agent.accountable.name ?? null,
          user_id: node.agent.accountable.user_id ?? null,
        }
      : null,
    under: null,
    responsibilities: [],
    matched_responsibility: null,
    agent_count: 0,
    agent: node.agent
      ? {
          status: node.agent.status,
          needs: node.agent.needs ?? null,
          role: node.title ?? null,
          description: null,
          trust: null,
        }
      : null,
  }
}

export function rowOfNode(node: LinesNode): PeopleSearchRow {
  if (node.kind === 'agent') return rowOfAgent(node)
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
    unit_path: node.unit_path ?? null,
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

export function useFixingRows({
  enabled,
  unit,
  includeAgents,
}: {
  enabled: boolean
  unit: string | undefined
  includeAgents: boolean
}) {
  return useQuery({
    queryKey: [...PEOPLE_KEY, 'fixing', unit ?? '', includeAgents],
    enabled,
    queryFn: async (): Promise<FixingRows> => {
      const page = (offset: number) =>
        reportingLines({
          depth: 0,
          highlights: ['needs_fixing'],
          reveal: true,
          includeAgents,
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
          if (
            node.highlight_match &&
            (node.kind === 'person' || (includeAgents && node.fix_reason))
          )
            matched.set(node.id, node)
        }),
      )
      const revealed = pages.reduce((sum, answer) => sum + (answer.highlight_revealed ?? 0), 0)
      const found = [...matched.values()].map((node) => ({ node, row: rowOfNode(node) }))
      return {
        rows: found.map(({ row }) => row),
        reasons: new Map(found.map(({ node, row }) => [rowReasonKey(row), node])),
        total,
        truncated: revealed < total,
      }
    },
  })
}
