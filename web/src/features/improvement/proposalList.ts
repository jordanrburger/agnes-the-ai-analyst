import type { ImprovementApi } from './api'
import { WAITING_STATUSES } from './format'
import type { ProposalListParams, ProposalSummary } from './types'

export const PROPOSAL_LIMIT = 200

function newestFirst(a: ProposalSummary, b: ProposalSummary): number {
  return (b.created_at ?? '').localeCompare(a.created_at ?? '')
}

async function allKinds(
  client: ImprovementApi,
  isAdmin: boolean,
  params: ProposalListParams,
): Promise<ProposalSummary[]> {
  const memory = await client.proposals({ ...params, target_kind: 'memory' })
  if (!isAdmin) return memory
  return [...memory, ...(await client.proposals({ ...params, target_kind: 'semantic_model' }))]
}

export async function listProposals(
  client: ImprovementApi,
  isAdmin: boolean,
): Promise<ProposalSummary[]> {
  const [waiting, recent] = await Promise.all([
    allKinds(client, isAdmin, { status: 'open' }),
    allKinds(client, isAdmin, {}),
  ])
  const decided = recent.filter((row) => !WAITING_STATUSES.includes(row.status))
  return [...waiting, ...decided].sort(newestFirst)
}

export function waitingCapped(rows: readonly ProposalSummary[] | undefined): boolean {
  const waiting = rows?.filter((row) => WAITING_STATUSES.includes(row.status)).length ?? 0
  return waiting >= PROPOSAL_LIMIT
}
