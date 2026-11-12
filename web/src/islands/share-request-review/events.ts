export const OPEN = 'agnes:share-request-open'
export const CHANGED = 'agnes:share-requests-changed'

export interface OpenDetail {
  requestId: string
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
