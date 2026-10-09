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

/** “12 people besides Dana” (“No one besides Dana”): a group's count leaves the owner out,
    and says so. Everyone counts the whole instance. Empty when it could not be counted. */
export function peopleCount(request: AdminAgentPendingShare, ownerName?: string | null): string {
  const n = request.member_count
  if (n === null || n === undefined) return ''
  if (request.is_everyone) return `${n} ${n === 1 ? 'person' : 'people'}`
  const owner = firstName(ownerName)
  return n === 0
    ? `No one besides ${owner}`
    : `${n} ${n === 1 ? 'person' : 'people'} besides ${owner}`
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

export function matchesRequest(item: ShareRequest, term: string): boolean {
  const { row, request } = item
  const haystack = [
    row.name,
    row.owner_name ?? '',
    row.owner_email ?? '',
    request.group ?? '',
    audienceName(request) ?? '',
  ]
    .join(' ')
    .toLowerCase()
  return haystack.includes(term.trim().toLowerCase())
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

// ---------------------------------------------------------------------------
// Grouping and sorting the list.
// ---------------------------------------------------------------------------

export type GroupBy = 'severity' | 'date' | 'agent' | 'owner' | 'group' | 'none'
export type SortBy = 'oldest' | 'newest' | 'people'

export const GROUP_BY_LABEL: Record<GroupBy, string> = {
  severity: 'Severity',
  date: 'Date requested',
  agent: 'Agent',
  owner: 'Owner',
  group: 'Shared with',
  none: 'None',
}

export const SORT_LABEL: Record<SortBy, string> = {
  oldest: 'Oldest first',
  newest: 'Newest first',
  people: 'Most people',
}

export const SEVERITY_ORDER = ['high', 'review', 'low', 'blocked'] as const

/** Waiting requests in the order asked: oldest first (the default), newest first, or the
    ones reaching the most people first (oldest first among equals). */
export function sortRequests(items: readonly ShareRequest[], by: SortBy): ShareRequest[] {
  const at = (i: ShareRequest) => i.request.created_at ?? ''
  const oldest = (a: ShareRequest, b: ShareRequest) => at(a).localeCompare(at(b))
  const sorted = [...items]
  if (by === 'newest') return sorted.sort((a, b) => oldest(b, a))
  if (by === 'people')
    return sorted.sort(
      (a, b) => (b.request.member_count ?? -1) - (a.request.member_count ?? -1) || oldest(a, b),
    )
  return sorted.sort(oldest)
}

export interface RequestGroup {
  key: string
  /** `severity` groups render as a pill; every other group is a plain label. */
  severity: (typeof SEVERITY_ORDER)[number] | null
  label: string
  rows: ShareRequest[]
}

const DATE_BUCKETS = ['Today', 'This week', 'Older'] as const

function dateBucket(request: AdminAgentPendingShare, now: number): (typeof DATE_BUCKETS)[number] {
  const ms = waitingMs(request, now)
  const startOfDay = new Date(now)
  startOfDay.setHours(0, 0, 0, 0)
  if (request.created_at && ms <= now - startOfDay.getTime()) return 'Today'
  return ms < 7 * DAY ? 'This week' : 'Older'
}

/** The rows split into groups, each keeping the incoming order (so sort first). `none`
    gives no groups. */
export function groupRequests(
  items: readonly ShareRequest[],
  by: GroupBy,
  now: number,
): RequestGroup[] | undefined {
  if (by === 'none') return undefined
  const buckets = new Map<string, RequestGroup>()
  const put = (
    key: string,
    label: string,
    severity: RequestGroup['severity'],
    row: ShareRequest,
  ) => {
    const group = buckets.get(key)
    if (group) group.rows.push(row)
    else buckets.set(key, { key, severity, label, rows: [row] })
  }
  for (const item of items) {
    const { row, request } = item
    if (by === 'severity') {
      const sev = request.severity ?? null
      put(`severity:${sev ?? 'none'}`, sev ?? 'Not rated', sev, item)
    } else if (by === 'date') {
      const bucket = dateBucket(request, now)
      put(`date:${bucket}`, bucket, null, item)
    } else if (by === 'agent') put(`agent:${row.id}`, row.name, null, item)
    else if (by === 'owner')
      put(`owner:${row.owner_id ?? ownerLabel(row)}`, ownerLabel(row), null, item)
    else
      put(`group:${request.group_id ?? audienceName(request)}`, audienceName(request), null, item)
  }
  const groups = [...buckets.values()]
  const rank = (g: RequestGroup) =>
    by === 'severity'
      ? g.severity === null
        ? SEVERITY_ORDER.length
        : SEVERITY_ORDER.indexOf(g.severity)
      : by === 'date'
        ? DATE_BUCKETS.indexOf(g.label as (typeof DATE_BUCKETS)[number])
        : 0
  return groups.sort(
    (a, b) =>
      rank(a) - rank(b) || a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }),
  )
}
