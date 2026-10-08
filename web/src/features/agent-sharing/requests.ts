import { firstName, ownerLabel } from '../admin-agents/PendingBlock'
import type { AdminAgentPendingShare, AdminAgentRow } from '../admin-agents/types'

/** One waiting share request, with the agent it is about. */
export interface ShareRequest {
  row: AdminAgentRow
  request: AdminAgentPendingShare
}

const HOUR = 3_600_000
const DAY = 24 * HOUR
/** A request waiting this long is flagged. */
export const STALE_AFTER_MS = 2 * DAY

/** Every waiting request across the inventory, longest-waiting first. */
export function shareRequestsOldestFirst(rows: readonly AdminAgentRow[]): ShareRequest[] {
  return rows
    .flatMap((row) => row.pending_shares.map((request) => ({ row, request })))
    .sort((a, b) => (a.request.created_at ?? '').localeCompare(b.request.created_at ?? ''))
}

/** Milliseconds a request has waited (0 when it has no usable timestamp). */
export function waitingMs(request: AdminAgentPendingShare, now: number): number {
  const iso = request.created_at
  if (!iso) return 0
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(iso)
  const at = Date.parse(hasZone || !iso.includes('T') ? iso : `${iso}Z`)
  return Number.isNaN(at) ? 0 : Math.max(0, now - at)
}

/** “<1 h”, “5 h”, “1 day”, “3 days”. */
export function ageText(ms: number): string {
  if (ms < HOUR) return '<1 h'
  if (ms < DAY) return `${Math.floor(ms / HOUR)} h`
  const days = Math.floor(ms / DAY)
  return `${days} ${days === 1 ? 'day' : 'days'}`
}

export const isStale = (ms: number): boolean => ms >= STALE_AFTER_MS

/** The audience's name: “Finance”, or “Everyone”. */
export function audienceName(request: Pick<AdminAgentPendingShare, 'group' | 'is_everyone'>) {
  return request.is_everyone ? 'Everyone' : request.group
}

/** “12 people” (empty when it could not be counted). */
export function peopleCount(request: AdminAgentPendingShare): string {
  const n = request.member_count
  if (n === null || n === undefined) return ''
  return `${n} ${n === 1 ? 'person' : 'people'}`
}

/** “12 people in Finance” / “214 people, everyone on the instance”. */
export function peopleIn(request: AdminAgentPendingShare): string {
  const count = peopleCount(request)
  if (request.is_everyone) return count ? `${count}, everyone on the instance` : 'Everyone'
  return count ? `${count} in ${request.group}` : request.group
}

/** Who asked, by name where we have one. */
export function askerName(row: AdminAgentRow, request: AdminAgentPendingShare): string {
  return request.requested_by_owner
    ? ownerLabel(row)
    : request.requested_by_email || ownerLabel(row)
}

export function askedByOwner(row: AdminAgentRow, request: AdminAgentPendingShare): boolean {
  if (request.requested_by_owner) return true
  const email = (request.requested_by_email ?? '').toLowerCase()
  return !email || email === (row.owner_email ?? '').toLowerCase()
}

/** The owner's account is deactivated or gone: nobody can answer for the agent. */
export const ownerIsGone = (row: AdminAgentRow): boolean =>
  row.owner_state === 'deactivated' || row.owner_state === 'missing'

export interface RequestChips {
  /** What is attached. */
  neutral: string[]
  /** What opens up wide, or leaves the agent without an owner: needs a closer look. */
  risk: string[]
  /** Something is unfinished. */
  caution: string[]
}

/** “1 package”, “2 skills”: what was attached, by type. */
function typedCounts(reach: AdminAgentRow['reach']): string[] {
  const counted = (n: number | undefined, one: string, many: string) =>
    n ? [`${n} ${n === 1 ? one : many}`] : []
  return [
    ...counted(reach.packages, 'package', 'packages'),
    ...counted(reach.collections, 'collection', 'collections'),
    ...counted(reach.memory_domains, 'memory domain', 'memory domains'),
    ...counted(reach.skills, 'skill', 'skills'),
    ...counted(reach.connections, 'connection', 'connections'),
  ]
}

export function requestChips(row: AdminAgentRow, request: AdminAgentPendingShare): RequestChips {
  const { reach } = row
  const owner = firstName(row.owner_name)
  let neutral = typedCounts(reach)
  if (neutral.length === 0) {
    // An inventory without the typed counts: the mixed totals are all there is.
    if (reach.knowledge > 0) neutral.push(`${reach.knowledge} knowledge`)
    if (reach.plugins > 0)
      neutral.push(`${reach.plugins} ${reach.plugins === 1 ? 'skill' : 'skills'}`)
  }
  neutral = [...neutral]
  const risk: string[] = []
  if (request.is_everyone) risk.push('Everyone')
  if (reach.tables_mode === 'all') risk.push(`All of ${owner}’s data`)
  if (reach.connections_mode === 'all') risk.push(`All of ${owner}’s connections`)
  if (ownerIsGone(row)) risk.push('Owner deactivated')
  if (neutral.length === 0 && !risk.some((r) => r.startsWith('All of'))) {
    neutral.push('Nothing attached')
  }
  const caution: string[] = []
  if (row.status !== 'ready') caution.push('Draft')
  return { neutral, risk, caution }
}

export type RequestFilter = 'all' | 'risk' | 'everyone' | 'stale'

export function matchesFilter(item: ShareRequest, filter: RequestFilter, now: number): boolean {
  switch (filter) {
    case 'all':
      return true
    case 'risk':
      return requestChips(item.row, item.request).risk.length > 0
    case 'everyone':
      return item.request.is_everyone
    case 'stale':
      return isStale(waitingMs(item.request, now))
  }
}

/** “7 waiting · oldest 3 days · 1 for everyone”. */
export function summaryText(items: readonly ShareRequest[], now: number): string {
  if (items.length === 0) return ''
  const oldest = Math.max(...items.map((i) => waitingMs(i.request, now)))
  const everyone = items.filter((i) => i.request.is_everyone).length
  return [
    `${items.length} waiting`,
    `oldest ${ageText(oldest)}`,
    everyone > 0 ? `${everyone} for everyone` : '',
  ]
    .filter(Boolean)
    .join(' · ')
}

/** Per-area line for the review: what one area of the agent reaches. */
export function areaLine(mode: 'all' | 'selected', row: AdminAgentRow): string {
  return mode === 'all' ? `Everything ${firstName(row.owner_name)} has` : 'Only what’s attached'
}
