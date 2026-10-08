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

export const CHANGES_DATA = 'Changes data'

export interface RequestRisk {
  label: string
  /** The mark it carries, so the list reads like the review's tags. */
  icon: 'change' | 'acts' | 'warn'
}

/** What the group would get that needs a closer look, in short labels. The
    audience is its own column, so “Everyone” is not repeated here. */
export function requestRisks(row: AdminAgentRow, request: AdminAgentPendingShare): RequestRisk[] {
  const { reach } = row
  const risks: RequestRisk[] = []
  const data = reach.tables_mode === 'all'
  const connections = reach.connections_mode === 'all'
  if (data && connections) risks.push({ label: 'All data, all connections', icon: 'warn' })
  else if (data) risks.push({ label: 'All data', icon: 'warn' })
  else if (connections) risks.push({ label: 'All connections', icon: 'warn' })
  if (request.can_change_data) risks.push({ label: CHANGES_DATA, icon: 'change' })
  if (request.acts_as_owner) risks.push({ label: `As ${firstName(row.owner_name)}`, icon: 'acts' })
  if (ownerIsGone(row)) risks.push({ label: 'Owner deactivated', icon: 'warn' })
  return risks
}

export interface RequestNews {
  label: string
  tone: 'new' | 'none' | 'empty' | 'unknown'
}

/** “4 new of 6”, “Nothing new”, “Nothing attached”; for an inventory without
    the summary, what is attached by type. */
export function requestNews(row: AdminAgentRow, request: AdminAgentPendingShare): RequestNews {
  const total = request.total_count
  const fresh = request.new_count
  if (fresh !== null && fresh !== undefined) {
    if (fresh > 0)
      return {
        label:
          total !== null && total !== undefined && total >= fresh
            ? `${fresh} new of ${total}`
            : `${fresh} new`,
        tone: 'new',
      }
    if (total === 0) return { label: 'Nothing attached', tone: 'empty' }
    return { label: 'Nothing new', tone: 'none' }
  }
  const typed = typedCounts(row.reach)
  if (typed.length > 0) return { label: typed.join(', '), tone: 'unknown' }
  const open = row.reach.tables_mode === 'all' || row.reach.connections_mode === 'all'
  return open ? { label: '', tone: 'unknown' } : { label: 'Nothing attached', tone: 'empty' }
}

/** Facet values for the “Risk” facet. */
export const RISK_FACET_VALUES = {
  acts: 'Uses the owner’s login',
  change: CHANGES_DATA,
  everyone: 'Shared with everyone',
  all: 'Open to all the owner’s data or connections',
  gone: 'Owner deactivated',
  draft: 'Draft agent',
} as const

export function riskFacetValues(row: AdminAgentRow, request: AdminAgentPendingShare): string[] {
  const out: string[] = []
  if (request.acts_as_owner) out.push(RISK_FACET_VALUES.acts)
  if (request.can_change_data) out.push(RISK_FACET_VALUES.change)
  if (request.is_everyone) out.push(RISK_FACET_VALUES.everyone)
  if (row.reach.tables_mode === 'all' || row.reach.connections_mode === 'all')
    out.push(RISK_FACET_VALUES.all)
  if (ownerIsGone(row)) out.push(RISK_FACET_VALUES.gone)
  if (row.status !== 'ready') out.push(RISK_FACET_VALUES.draft)
  return out
}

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

/** Per-area line for the review: what one area of the agent reaches. */
export function areaLine(mode: 'all' | 'selected', row: AdminAgentRow): string {
  return mode === 'all' ? `Everything ${firstName(row.owner_name)} has` : 'Only what’s attached'
}
