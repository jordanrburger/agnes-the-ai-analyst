import type { components } from '../../api/schema'
import { formatTimestamp } from '../../patterns/timeFormat'
import { firstName, ownerLabel, requesterDeleted } from '../admin-agents/PendingBlock'
import type { AdminAgentPendingShare, AdminAgentRow } from '../admin-agents/types'
import { pluralize } from '../../patterns/pluralize'
import { personLabel } from '../../patterns/personLabel'

export { pendingRequesterName as askerName } from '../admin-agents/PendingBlock'

/** One waiting share request, with the agent it is about. */
export interface ShareRequest {
  row: AdminAgentRow
  request: AdminAgentPendingShare
}

export type TemplateShareRequest = components['schemas']['ShareRequestItem']

export interface TemplateRequest {
  template: TemplateShareRequest
}

export type AnyRequest = ShareRequest | TemplateRequest

export type RequestKind = 'agent' | 'template'

export const REQUEST_KIND_LABEL: Record<RequestKind, string> = {
  agent: 'Agent',
  template: 'Template',
}

export const isTemplateRequest = (r: AnyRequest): r is TemplateRequest => 'template' in r

export const requestKind = (r: AnyRequest): RequestKind =>
  isTemplateRequest(r) ? 'template' : 'agent'

export const requestId = (r: AnyRequest): string =>
  isTemplateRequest(r) ? r.template.id : r.request.request_id

export const requestName = (r: AnyRequest): string =>
  isTemplateRequest(r) ? r.template.resource_name : r.row.name

export const requestSeed = (r: AnyRequest): string =>
  isTemplateRequest(r) ? r.template.resource_id : r.row.id

export const templateRequesterName = (r: TemplateShareRequest): string =>
  personLabel({
    id: r.requested_by,
    name: r.requested_by_name,
    email: r.requested_by_email,
    deleted: r.requested_by_deleted === true,
  })

export const requestOwner = (r: AnyRequest): string =>
  isTemplateRequest(r) ? templateRequesterName(r.template) : ownerLabel(r.row)

const requestOwnerKey = (r: AnyRequest): string =>
  isTemplateRequest(r) ? r.template.requested_by : (r.row.owner_id ?? ownerLabel(r.row))

const requestOwnerName = (r: AnyRequest): string | null | undefined =>
  isTemplateRequest(r) ? r.template.requested_by_name : r.row.owner_name

export type RequestAudience = Pick<
  AdminAgentPendingShare,
  'group' | 'group_id' | 'is_everyone' | 'member_count' | 'created_at' | 'severity'
>

export function requestAudience(r: AnyRequest): RequestAudience {
  if (!isTemplateRequest(r)) return r.request
  const t = r.template
  return {
    group: t.requested_group_name,
    group_id: t.requested_group_id,
    is_everyone: t.is_everyone,
    member_count: t.member_count,
    created_at: t.created_at,
    severity: null,
  }
}

export function sharedWithParts(r: AnyRequest): { group: string; people: string } {
  const audience = requestAudience(r)
  return { group: audienceName(audience), people: peopleCount(audience, requestOwnerName(r)) }
}

export const TEMPLATE_GETS = 'Its instructions, to start their own agent'

export const requestGets = (r: AnyRequest): string | null =>
  isTemplateRequest(r) ? TEMPLATE_GETS : (r.request.why ?? null)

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
export function waitingMs(
  request: Pick<AdminAgentPendingShare, 'created_at'>,
  now: number,
): number {
  const iso = request.created_at
  if (!iso) return 0
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(iso)
  const at = Date.parse(hasZone || !iso.includes('T') ? iso : `${iso}Z`)
  return Number.isNaN(at) ? 0 : Math.max(0, now - at)
}

export function askedText(
  request: Pick<AdminAgentPendingShare, 'created_at'>,
  now: number,
): string {
  return formatTimestamp(request.created_at, { now: new Date(now) })
}

export const isStale = (ms: number): boolean => ms >= STALE_AFTER_MS

/** The audience's name: “Finance”, or “Everyone”. */
export function audienceName(request: Pick<AdminAgentPendingShare, 'group' | 'is_everyone'>) {
  return request.is_everyone ? 'Everyone' : request.group
}

export function quotedAudience(request: Pick<AdminAgentPendingShare, 'group' | 'is_everyone'>) {
  return request.is_everyone ? 'Everyone' : `“${request.group}”`
}

/** “12 people besides Dana” (“No one besides Dana”): a group's count leaves the owner out,
    and says so. Everyone counts the whole instance. Empty when it could not be counted. */
export function peopleCount(
  request: Pick<AdminAgentPendingShare, 'member_count' | 'is_everyone'>,
  ownerName?: string | null,
): string {
  const n = request.member_count
  if (n === null || n === undefined) return ''
  if (request.is_everyone) return pluralize(n, 'person', 'people')
  const owner = firstName(ownerName)
  return n === 0
    ? `No one besides ${owner}`
    : `${pluralize(n, 'person', 'people')} besides ${owner}`
}

export function askedByOwner(row: AdminAgentRow, request: AdminAgentPendingShare): boolean {
  if (request.requested_by_owner) return true
  if (requesterDeleted(row, request)) return false
  const email = (request.requested_by_email ?? '').toLowerCase()
  return !email || email === (row.owner_email ?? '').toLowerCase()
}

/** The owner's account is deactivated or gone: nobody can answer for the agent. */
export const ownerIsGone = (row: AdminAgentRow): boolean =>
  row.owner_state === 'deactivated' || row.owner_state === 'missing'

export function requestSearchText(item: AnyRequest): string[] {
  const audience = requestAudience(item)
  if (isTemplateRequest(item))
    return [
      item.template.resource_name,
      templateRequesterName(item.template),
      item.template.requested_by_email,
      item.template.requested_by,
      audience.group,
      audienceName(audience),
    ]
  const { row, request } = item
  return [
    row.name,
    ownerLabel(row),
    row.owner_id ?? '',
    row.owner_email ?? '',
    request.group ?? '',
    audienceName(request) ?? '',
  ]
}

/** “7 waiting · oldest 3 days · 1 for everyone”. */
export function summaryText(items: readonly AnyRequest[], now: number): string {
  if (items.length === 0) return ''
  const audiences = items.map(requestAudience)
  const oldest = audiences.reduce((a, b) => (waitingMs(b, now) > waitingMs(a, now) ? b : a))
  const everyone = audiences.filter((a) => a.is_everyone).length
  return [
    `${items.length} waiting`,
    oldest.created_at ? `oldest ${askedText(oldest, now)}` : '',
    everyone > 0 ? `${everyone} for everyone` : '',
  ]
    .filter(Boolean)
    .join(' · ')
}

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
export function sortRequests<T extends AnyRequest>(items: readonly T[], by: SortBy): T[] {
  const at = (i: T) => requestAudience(i).created_at ?? ''
  const oldest = (a: T, b: T) => at(a).localeCompare(at(b))
  const people = (i: T) => requestAudience(i).member_count ?? -1
  const sorted = [...items]
  if (by === 'newest') return sorted.sort((a, b) => oldest(b, a))
  if (by === 'people') return sorted.sort((a, b) => people(b) - people(a) || oldest(a, b))
  return sorted.sort(oldest)
}

export interface RequestGroup {
  key: string
  /** `severity` groups render as a pill; every other group is a plain label. */
  severity: (typeof SEVERITY_ORDER)[number] | null
  label: string
  rows: AnyRequest[]
}

const DATE_BUCKETS = ['Today', 'This week', 'Older'] as const

function dateBucket(request: RequestAudience, now: number): (typeof DATE_BUCKETS)[number] {
  const ms = waitingMs(request, now)
  const startOfDay = new Date(now)
  startOfDay.setHours(0, 0, 0, 0)
  if (request.created_at && ms <= now - startOfDay.getTime()) return 'Today'
  return ms < 7 * DAY ? 'This week' : 'Older'
}

/** The rows split into groups, each keeping the incoming order (so sort first). `none`
    gives no groups. */
export function groupRequests(
  items: readonly AnyRequest[],
  by: GroupBy,
  now: number,
): RequestGroup[] | undefined {
  if (by === 'none') return undefined
  const buckets = new Map<string, RequestGroup>()
  const put = (key: string, label: string, severity: RequestGroup['severity'], row: AnyRequest) => {
    const group = buckets.get(key)
    if (group) group.rows.push(row)
    else buckets.set(key, { key, severity, label, rows: [row] })
  }
  for (const item of items) {
    const request = requestAudience(item)
    if (by === 'severity') {
      const sev = request.severity ?? null
      put(`severity:${sev ?? 'none'}`, sev ?? 'Not rated', sev, item)
    } else if (by === 'date') {
      const bucket = dateBucket(request, now)
      put(`date:${bucket}`, bucket, null, item)
    } else if (by === 'agent')
      put(`${requestKind(item)}:${requestSeed(item)}`, requestName(item), null, item)
    else if (by === 'owner') put(`owner:${requestOwnerKey(item)}`, requestOwner(item), null, item)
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
