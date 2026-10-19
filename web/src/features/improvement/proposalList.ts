import { ApiError } from '../../api/errors'
import type { ImprovementApi } from './api'
import { WAITING_STATUSES } from './format'
import type { ProposalListParams, ProposalPage, ProposalSummary } from './types'

export const PROPOSAL_PAGE_SIZE = 100

type Kind = 'memory' | 'semantic_model'
const KINDS: readonly Kind[] = ['memory', 'semantic_model']
type Status = NonNullable<ProposalListParams['status']>
export type KindOffsets = Partial<Record<Kind, number>>
export type StatusCounts = Record<string, number>

export interface ProposalsPage {
  rows: ProposalSummary[]
  counts: StatusCounts
  next: KindOffsets | null
}

export const FIRST_OFFSETS: KindOffsets = { memory: 0, semantic_model: 0 }

function sumCounts(all: readonly StatusCounts[]): StatusCounts {
  const total: StatusCounts = {}
  for (const counts of all)
    for (const [status, n] of Object.entries(counts)) total[status] = (total[status] ?? 0) + n
  return total
}

export function statusTotal(counts: StatusCounts, status: Status): number {
  const statuses = status === 'open' ? WAITING_STATUSES : [status]
  return statuses.reduce((sum, name) => sum + (counts[name] ?? 0), 0)
}

function newestFirst(a: ProposalSummary, b: ProposalSummary): number {
  return (b.created_at ?? '').localeCompare(a.created_at ?? '')
}

async function pageOrEmpty(
  client: ImprovementApi,
  kind: Kind,
  params: ProposalListParams,
): Promise<ProposalPage> {
  try {
    return await client.proposalPage({ ...params, target_kind: kind })
  } catch (error) {
    if (kind === 'semantic_model' && error instanceof ApiError && error.status === 403)
      return { proposals: [], status_counts: {} }
    throw error
  }
}

async function fetchKind(client: ImprovementApi, kind: Kind, status: Status, offset: number) {
  const page = await pageOrEmpty(client, kind, { status, limit: PROPOSAL_PAGE_SIZE, offset })
  const reached = offset + page.proposals.length
  const more = reached < statusTotal(page.status_counts ?? {}, status)
  return { kind, rows: page.proposals, counts: page.status_counts ?? {}, reached, more }
}

export async function fetchProposalsPage(
  client: ImprovementApi,
  status: Status,
  offsets: KindOffsets,
): Promise<ProposalsPage> {
  const pages = await Promise.all(
    KINDS.flatMap((kind) => {
      const offset = offsets[kind]
      return offset === undefined ? [] : [fetchKind(client, kind, status, offset)]
    }),
  )
  const next: KindOffsets = {}
  for (const page of pages) if (page.more) next[page.kind] = page.reached
  return {
    rows: pages.flatMap((page) => page.rows).sort(newestFirst),
    counts: sumCounts(pages.map((page) => page.counts)),
    next: Object.keys(next).length > 0 ? next : null,
  }
}

export function mergePages(pages: readonly ProposalsPage[] | undefined): ProposalSummary[] {
  const byId = new Map<string, ProposalSummary>()
  for (const page of pages ?? []) for (const row of page.rows) byId.set(row.id, row)
  return [...byId.values()]
}
