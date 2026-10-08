import { firstName } from '../admin-agents/PendingBlock'
import type { SharePreview, SharePreviewItem } from '../admin-agents/types'
import { audienceName, ownerIsGone, type ShareRequest } from './requests'

export type Area = SharePreview['everything_areas'][number]
export const AREAS: readonly Area[] = ['data', 'skills', 'connections', 'memory']
export const AREA_LABEL: Record<Area, string> = {
  data: 'Data',
  skills: 'Skills',
  connections: 'Connections',
  memory: 'Memory',
}

export type AttentionTone = 'block' | 'risk' | 'caution' | 'info'
export type AttentionIcon = 'key' | 'globe' | 'grow' | 'pencil' | 'userx' | 'draft' | 'empty'

/** One thing to weigh before deciding: the subject in bold, a short predicate, and
    an optional second line that says something the first does not. */
export interface AttentionRow {
  id: string
  tone: AttentionTone
  icon: AttentionIcon
  subject: string
  predicate?: string
  detail?: string
}

/** “A”, “A and B”, “A, B and C”. */
export function listNames(names: readonly string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** Up to three names, then “and N more”: a risk row stays one line. */
function someNames(names: readonly string[]): string {
  return names.length <= 3
    ? listNames(names)
    : listNames([...names.slice(0, 2), `${names.length - 2} more`])
}

/** “Dana’s”, or “the owner’s” when the owner has no name. */
export function possessive(owner: string): string {
  return owner === 'the owner' ? 'the owner’s' : `${owner}’s`
}

export interface AreaStats {
  total: number
  new: number
  has: number
  unknown: number
}

const EMPTY_STATS: AreaStats = { total: 0, new: 0, has: 0, unknown: 0 }

/** How one area splits for the group, over everything it reaches (the server counts
    before its display cap); worked out from the rows when an older server sent none. */
export function areaStats(preview: SharePreview, area: Area): AreaStats {
  const sent = preview.area_counts?.[area]
  if (sent) return sent
  const rows = preview.items.filter((i) => i.area === area)
  return {
    total: rows.length,
    new: rows.filter((i) => i.group_has === false).length,
    has: rows.filter((i) => i.group_has === true).length,
    unknown: rows.filter((i) => i.group_has === null || i.group_has === undefined).length,
  }
}

export function previewTotals(preview: SharePreview): AreaStats {
  return AREAS.map((a) => areaStats(preview, a)).reduce(
    (sum, s) => ({
      total: sum.total + s.total,
      new: sum.new + s.new,
      has: sum.has + s.has,
      unknown: sum.unknown + s.unknown,
    }),
    EMPTY_STATS,
  )
}

export interface NewSummary {
  /** Items the group does not hold yet. */
  fresh: number
  /** Items that could be checked at all: new plus already held. */
  checked: number
  /** What could not be checked, in words; `null` when everything could. */
  unchecked: string | null
}

/** How much of what the agent reaches is new for the group; `null` when the group
    says nothing about it (Everyone, or nothing could be checked). Items that cannot
    be checked stay out of the ratio and are named in words. */
export function newSummary(preview: SharePreview): NewSummary | null {
  if (preview.is_everyone) return null
  const totals = previewTotals(preview)
  const checked = totals.new + totals.has
  if (checked === 0) return null
  let unchecked: string | null = null
  if (totals.unknown > 0) {
    const memoryOnly = areaStats(preview, 'memory').unknown === totals.unknown
    unchecked = memoryOnly
      ? 'Memory can’t be checked.'
      : `${totals.unknown} ${totals.unknown === 1 ? 'item' : 'items'} can’t be checked.`
  }
  return { fresh: totals.new, checked, unchecked }
}

/** Facts to weigh before an approval, from the preview once it is there; until then
    (or if it fails) from what the inventory already knows. */
function flagsFor(item: ShareRequest, preview: SharePreview | undefined): string[] {
  if (preview) return preview.flags
  const { reach } = item.row
  return [
    item.request.is_everyone && 'everyone',
    reach.tables_mode === 'all' && 'all_data',
    reach.connections_mode === 'all' && 'all_connections',
    item.row.status !== 'ready' && 'draft',
  ].filter((f): f is string => !!f)
}

/** The things to weigh before deciding, as rows: a blocking owner first, then risks,
    then cautions. */
export function attentionRows(
  item: ShareRequest,
  preview: SharePreview | undefined,
): AttentionRow[] {
  const owner = firstName(item.row.owner_name)
  const ownerPoss = possessive(owner)
  const target = audienceName(item.request)
  const connections = (preview?.items ?? []).filter((i) => i.type === 'connection')
  const namesWhere = (pick: (i: SharePreviewItem) => boolean | null | undefined) =>
    connections.filter(pick).map((i) => i.name)
  const flags = flagsFor(item, preview)
  const has = (flag: string) => flags.includes(flag)
  const rows: AttentionRow[] = []

  if (ownerIsGone(item.row))
    rows.push({
      id: 'owner_gone',
      tone: 'block',
      icon: 'userx',
      subject:
        item.row.owner_state === 'missing'
          ? 'The owner’s account is gone'
          : `${item.row.owner_name || item.row.owner_email || 'The owner'} is deactivated`,
      detail:
        'The agent can’t answer anyone until someone takes it over. Decline it, or leave it waiting.',
    })

  if (has('everyone'))
    rows.push({
      id: 'everyone',
      tone: 'risk',
      icon: 'globe',
      subject: 'Everyone',
      predicate: 'on the instance gets it',
      detail: 'Including people who join later.',
    })

  const open = [has('all_data') && 'data', has('all_connections') && 'connections'].filter(
    (a): a is string => !!a,
  )
  if (open.length > 0)
    rows.push({
      id: 'open',
      tone: 'risk',
      icon: 'grow',
      subject: `All of ${ownerPoss} ${listNames(open)}`,
      predicate: '· open-ended',
      detail: `The list below is today’s. It grows whenever ${owner} gets more access.`,
    })

  if (has('acts_as_owner')) {
    const names = namesWhere((i) => i.acts_as_owner)
    rows.push({
      id: 'acts_as_owner',
      tone: 'risk',
      icon: 'key',
      subject: names.length > 0 ? someNames(names) : 'Connections',
      predicate: `${names.length === 1 ? 'acts' : 'act'} as ${owner}`,
      detail: `${target} gets ${possessive(owner)} rights there`,
    })
  }

  if (has('can_change_data')) {
    const names = namesWhere((i) => i.can_change_data)
    rows.push({
      id: 'can_change_data',
      tone: 'risk',
      icon: 'pencil',
      subject: names.length > 0 ? someNames(names) : 'Some connections',
      predicate: 'can change data',
    })
  }

  if (has('draft'))
    rows.push({
      id: 'draft',
      tone: 'caution',
      icon: 'draft',
      subject: 'Draft',
      predicate: '· the owner hasn’t finished it',
    })

  if (
    preview &&
    preview.everything_areas.length === 0 &&
    preview.unresolved_areas.length === 0 &&
    previewTotals(preview).total === 0
  )
    rows.push({
      id: 'nothing',
      tone: 'caution',
      icon: 'empty',
      subject: 'Nothing attached yet',
      detail: `${target} would get a chat with no data, skills or connections. Worth asking ${owner} to finish it.`,
    })
  return rows
}

export interface AreaBlock {
  area: Area
  /** Rows listed (capped for an open area), sorted by `rowBand`. */
  rows: SharePreviewItem[]
  /** Counts over everything the area reaches, not just the listed rows. */
  stats: AreaStats
  /** The area is open-ended: everything the owner can reach today. */
  open: boolean
  unresolved: boolean
}

/** Risky first, then new, then cannot-tell, then already held. */
export function rowBand(item: SharePreviewItem): 0 | 1 | 2 | 3 {
  if (item.acts_as_owner || item.can_change_data) return 0
  if (item.group_has === false) return 1
  if (item.group_has === true) return 3
  return 2
}

const byName = (a: SharePreviewItem, b: SharePreviewItem) =>
  a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' })

export function sortRows(rows: readonly SharePreviewItem[]): SharePreviewItem[] {
  return [...rows].sort((a, b) => rowBand(a) - rowBand(b) || byName(a, b))
}

/** The preview's areas worth showing, in a fixed order. */
export function areaBlocks(preview: SharePreview): AreaBlock[] {
  const open = new Set<string>(preview.everything_areas)
  const unresolved = new Set<string>(preview.unresolved_areas)
  return AREAS.map((area) => ({
    area,
    rows: sortRows(preview.items.filter((i) => i.area === area)),
    stats: areaStats(preview, area),
    open: open.has(area),
    unresolved: unresolved.has(area),
  })).filter((b) => b.rows.length > 0 || b.open || b.unresolved)
}

/** Areas this small are always fully open. */
export const SMALL_AREA = 5

export type Fold = 'closed' | 'partial' | 'all'

const isPriority = (i: SharePreviewItem) => rowBand(i) <= 1

/** The rows an area shows before anyone asks for more: every risky row, and new ones
    until five rows are on screen. */
function priorityRows(block: AreaBlock): SharePreviewItem[] {
  let room = SMALL_AREA
  return block.rows.filter((i) => {
    if (rowBand(i) === 0) return true
    if (rowBand(i) === 1 && room > 0) {
      room -= 1
      return true
    }
    return false
  })
}

/** How an area starts: small ones open, big ones show what matters, and one with
    nothing risky or new is folded. */
export function initialFold(block: AreaBlock, everyone = false): Fold {
  const priority = block.rows.some(isPriority)
  // Nothing new or risky for this group: fold it, whatever its size. Everyone has
  // no per-group status, so there only size decides.
  if (!priority && !everyone) return 'closed'
  if (block.rows.length <= SMALL_AREA) return 'all'
  return priority ? 'partial' : 'closed'
}

/** What a click on the header does. */
export function toggleFold(block: AreaBlock, current: Fold): Fold {
  if (current !== 'closed') return 'closed'
  return block.rows.some(isPriority) && block.rows.length > SMALL_AREA ? 'partial' : 'all'
}

export function visibleRows(
  block: AreaBlock,
  fold: Fold,
): { shown: SharePreviewItem[]; hidden: SharePreviewItem[] } {
  if (fold === 'closed') return { shown: [], hidden: block.rows }
  if (fold === 'all') return { shown: block.rows, hidden: [] }
  const shown = priorityRows(block)
  return { shown, hidden: block.rows.filter((i) => !shown.includes(i)) }
}

/** “Show 8 more new · 11 they already have”. */
export function hiddenLabel(hidden: readonly SharePreviewItem[], everyone: boolean): string {
  const fresh = hidden.filter((i) => i.group_has === false).length
  const held = hidden.filter((i) => i.group_has === true).length
  const other = hidden.length - fresh - held
  if (everyone || (fresh === 0 && held === 0)) return `Show ${hidden.length} more`
  const parts = [
    fresh > 0 && `${fresh} more new`,
    other > 0 && `${other} can’t be checked`,
    held > 0 && `${held} they already have`,
  ].filter((p): p is string => !!p)
  return `Show ${parts.join(' · ')}`
}

/** The rows an open area left out at the display cap: “12 more, all new”. */
export function tailLabel(block: AreaBlock, everyone: boolean): string | null {
  const count = block.stats.total - block.rows.length
  if (count <= 0) return null
  if (everyone) return `${count} more`
  const fresh = block.stats.new - block.rows.filter((i) => i.group_has === false).length
  const held = block.stats.has - block.rows.filter((i) => i.group_has === true).length
  const unknown = count - fresh - held
  if (fresh === count) return `${count} more, all new`
  if (held === count) return `${count} more, all they have`
  if (unknown === count) return `${count} more, can’t be checked`
  const parts = [
    fresh > 0 && `${fresh} new`,
    held > 0 && `${held} they have`,
    unknown > 0 && `${unknown} can’t be checked`,
  ].filter((p): p is string => !!p)
  return `${count} more · ${parts.join(' · ')}`
}

export interface AreaSummary {
  /** “11 new”, in the accent colour. */
  fresh: string | null
  /** “11 have it”, “all 6 they already have”, “can’t be checked”. */
  rest: string | null
  risks: { kind: 'change' | 'acts'; label: string }[]
}

/** What an area's header says about what is inside, folded or not. */
export function areaSummary(block: AreaBlock, owner: string, everyone: boolean): AreaSummary {
  const { total, new: fresh, has, unknown } = block.stats
  const changes = block.rows.filter((i) => i.can_change_data).length
  const acts = block.rows.filter((i) => i.acts_as_owner).length
  const risks: AreaSummary['risks'] = [
    ...(changes > 0 ? [{ kind: 'change' as const, label: `${changes} changes data` }] : []),
    ...(acts > 0 ? [{ kind: 'acts' as const, label: `${acts} as ${owner}` }] : []),
  ]
  if (everyone || total === 0) return { fresh: null, rest: null, risks }
  if (fresh === 0 && has === total)
    return {
      fresh: null,
      rest: total === 1 ? 'they already have it' : `all ${total} they already have`,
      risks,
    }
  if (fresh === 0 && unknown === total) return { fresh: null, rest: 'can’t be checked', risks }
  const rest = [has > 0 && `${has} have it`, unknown > 0 && `${unknown} can’t be checked`].filter(
    (p): p is string => !!p,
  )
  return {
    fresh: fresh > 0 ? `${fresh} new` : null,
    rest: rest.length > 0 ? rest.join(' · ') : null,
    risks,
  }
}

export interface MetaParts {
  /** Plain text under the name (“3 tables”, “Collection · Close steps”). */
  lead: string
  /** A package's table names, sorted the way a person reads them. */
  tables: string[]
  /** Tables the server did not send names for. */
  moreTables: number
}

export function naturalSort(names: readonly string[]): string[] {
  return [...names].sort((a, b) =>
    a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }),
  )
}

/** The row's meta line. A package says how many tables it holds; its names go in a
    tooltip. */
export function metaParts(item: SharePreviewItem): MetaParts {
  const detail = item.detail ?? ''
  const prefix = item.type === 'collection' ? 'Collection' : item.type === 'table' ? 'Table' : ''
  const tables = naturalSort(item.tables ?? [])
  return {
    lead: [prefix, detail].filter(Boolean).join(' · '),
    tables,
    moreTables: Math.max(0, (item.table_count ?? tables.length) - tables.length),
  }
}

/** The people in a group, in the order the review lists them: active members, then the
    owner, then deactivated accounts (greyed, and not counted). */
export interface Member {
  user_id: string
  email: string
  name?: string | null
  active?: boolean
}

export interface MemberView {
  ordered: Member[]
  /** Active members other than the owner: the number the audience strip shows. */
  counted: number
}

export function memberView(members: readonly Member[], ownerId: string | null): MemberView {
  const label = (m: Member) => (m.name || m.email).toLowerCase()
  const sorted = [...members].sort((a, b) => label(a).localeCompare(label(b)))
  const active = sorted.filter((m) => m.active !== false && m.user_id !== ownerId)
  const owner = sorted.filter((m) => m.active !== false && m.user_id === ownerId)
  const inactive = sorted.filter((m) => m.active === false)
  return { ordered: [...active, ...owner, ...inactive], counted: active.length }
}

/** A group this size or smaller lists everyone; a bigger one gets search. */
export const SMALL_GROUP = 10
export const MEMBER_PEEK = 5

/** “3 days ago”; “just now” inside the first hour. */
export function agoText(ms: number, age: string): string {
  return ms < 3_600_000 ? 'just now' : `${age} ago`
}
