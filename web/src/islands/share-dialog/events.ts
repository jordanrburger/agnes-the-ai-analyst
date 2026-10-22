export const OPEN = 'agnes:share-dialog-open'
export const SAVED = 'agnes:share-dialog-saved'
export const CLOSED = 'agnes:share-dialog-closed'
export const DECLINES_SEEN = 'agnes:share-dialog-declines-seen'

export interface OpenDetail {
  resourceType: string
  resourceId: string
  title?: string
  note?: string
  approvalRequired?: boolean
  draft?: boolean
  isAdmin?: boolean
  linkUrl?: string
  publicLinks?: boolean
  instanceName?: string
}

export function asOpenDetail(detail: unknown): OpenDetail | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  if (typeof d.resourceType !== 'string' || !d.resourceType) return null
  if (typeof d.resourceId !== 'string' || !d.resourceId) return null
  const str = (v: unknown) => (typeof v === 'string' ? v : undefined)
  return {
    resourceType: d.resourceType,
    resourceId: d.resourceId,
    title: str(d.title),
    note: str(d.note),
    approvalRequired: d.approvalRequired === true,
    draft: d.draft === true,
    isAdmin: d.isAdmin === true,
    linkUrl: str(d.linkUrl),
    publicLinks: d.publicLinks === true,
    instanceName: str(d.instanceName),
  }
}
