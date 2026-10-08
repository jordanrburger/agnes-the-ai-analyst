/** The host contract with the Jinja Access page (ADR-FE-7 rule 2).
 *  admin_access.js dispatches OPEN; the island answers with CHANGED whenever
 *  what Access shows may be out of date (a decision was saved, or the request
 *  turned out to be decided already). What the page does about it is the
 *  page's: it refetches its own data. */
export const OPEN = 'agnes:share-request-open'
export const CHANGED = 'agnes:share-requests-changed'

export interface OpenDetail {
  requestId: string
  /** The request's agent, when the host knows it: lets the island say what
      became of a request that is no longer waiting. */
  agentId?: string
}

export function asOpenDetail(detail: unknown): OpenDetail | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  if (typeof d.requestId !== 'string' || !d.requestId) return null
  return typeof d.agentId === 'string' && d.agentId
    ? { requestId: d.requestId, agentId: d.agentId }
    : { requestId: d.requestId }
}
