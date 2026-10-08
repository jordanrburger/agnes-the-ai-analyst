import { firstName } from '../admin-agents/PendingBlock'
import type { SharePreview, SharePreviewItem } from '../admin-agents/types'
import { audienceName, ownerIsGone, requestChips, type ShareRequest } from './requests'

export type Area = SharePreview['everything_areas'][number]
export const AREAS: readonly Area[] = ['data', 'skills', 'connections', 'memory']
export const AREA_LABEL: Record<Area, string> = {
  data: 'Data',
  skills: 'Skills',
  connections: 'Connections',
  memory: 'Memory',
}

export type AttentionTone = 'risk' | 'info' | 'caution'
export type AttentionIcon = 'key' | 'plus' | 'globe' | 'grow' | 'pencil' | 'person' | 'draft'

/** One thing to weigh before deciding: a fact, and what it means. */
export interface AttentionRow {
  id: string
  tone: AttentionTone
  icon: AttentionIcon
  title: string
  detail?: string
}

/** “A”, “A and B”, “A, B and C”. */
export function listNames(names: readonly string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** “Dana’s”, or “the owner’s” when the owner has no name. */
export function possessive(owner: string): string {
  return owner === 'the owner' ? 'the owner’s' : `${owner}’s`
}

/** The things to weigh before deciding, as rows. From the preview once it is
    there; until then (or if it fails) from what the inventory already knows. */
export function attentionRows(
  item: ShareRequest,
  preview: SharePreview | undefined,
): AttentionRow[] {
  if (!preview) {
    const chips = requestChips(item.row, item.request)
    return [
      ...chips.risk.map((title) => ({
        id: title,
        tone: 'risk' as const,
        icon: 'person' as const,
        title,
      })),
      ...chips.caution.map((title) => ({
        id: title,
        tone: 'caution' as const,
        icon: 'draft' as const,
        title,
      })),
    ]
  }
  const owner = firstName(item.row.owner_name)
  const ownerPoss = possessive(owner)
  const target = audienceName(item.request)
  const connections = preview.items.filter((i) => i.type === 'connection')
  const namesWhere = (pick: (i: SharePreviewItem) => boolean | null | undefined) =>
    connections.filter(pick).map((i) => i.name)
  const has = (flag: string) => preview.flags.includes(flag)
  const rows: AttentionRow[] = []

  if (has('everyone'))
    rows.push({
      id: 'everyone',
      tone: 'risk',
      icon: 'globe',
      title: 'Everyone on the instance gets it',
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
      title: `Uses all of ${ownerPoss} ${listNames(open)}`,
      detail: `The list below is today’s. It grows whenever ${owner} gets more access.`,
    })

  if (has('acts_as_owner')) {
    const names = namesWhere((i) => i.acts_as_owner)
    const where = names.length > 0 ? listNames(names) : null
    rows.push({
      id: 'acts_as_owner',
      tone: 'risk',
      icon: 'key',
      title: where
        ? `${where} ${names.length === 1 ? 'runs' : 'run'} with ${ownerPoss} own login`
        : `Connections run with ${ownerPoss} own login`,
      detail: `${target} can do in ${where ?? 'them'} whatever ${owner} can.`,
    })
  }

  if (has('can_change_data')) {
    const names = namesWhere((i) => i.can_change_data)
    rows.push({
      id: 'can_change_data',
      tone: 'risk',
      icon: 'pencil',
      title:
        names.length > 0
          ? `${listNames(names)} can change data`
          : 'Some connections can change data',
      detail: 'What it does there is a real change, not a preview.',
    })
  }

  if (ownerIsGone(item.row) || has('owner_deactivated'))
    rows.push({
      id: 'owner_deactivated',
      tone: 'risk',
      icon: 'person',
      title:
        item.row.owner_state === 'missing' ? 'The owner’s account is gone' : 'Owner deactivated',
      detail: 'Nobody is accountable for what it does.',
    })

  if (has('draft'))
    rows.push({
      id: 'draft',
      tone: 'caution',
      icon: 'draft',
      title: 'The agent is still a draft',
      detail: 'Its setup may change before anyone uses it.',
    })

  if (has('new_for_group')) {
    const fresh = preview.items.filter((i) => i.group_has === false)
    const names = fresh.slice(0, 2).map((i) => i.name)
    const more = fresh.length - names.length
    rows.push({
      id: 'new_for_group',
      tone: 'info',
      icon: 'plus',
      title:
        fresh.length > 0
          ? `Opens ${fresh.length} ${fresh.length === 1 ? 'thing' : 'things'} ${target} doesn’t have yet`
          : `Opens things ${target} doesn’t have yet`,
      detail:
        fresh.length > 0
          ? `${listNames(more > 0 ? [...names, `${more} more`] : names)}.`
          : undefined,
    })
  }
  return rows
}

export interface AreaBlock {
  area: Area
  rows: SharePreviewItem[]
  /** The area is open-ended: everything the owner can reach today. */
  open: boolean
  unresolved: boolean
  /** Rows left out of an open area at the display cap. */
  more: number
}

/** The preview's areas worth showing, in a fixed order. */
export function areaBlocks(preview: SharePreview): AreaBlock[] {
  const open = new Set<string>(preview.everything_areas)
  const unresolved = new Set<string>(preview.unresolved_areas)
  return AREAS.map((area) => ({
    area,
    rows: preview.items.filter((i) => i.area === area),
    open: open.has(area),
    unresolved: unresolved.has(area),
    more: preview.truncated[area] ?? 0,
  })).filter((b) => b.rows.length > 0 || b.open || b.unresolved)
}

/** How much of what is listed the group does not have yet; `null` when the
    group says nothing about it (Everyone, or nothing could be checked). */
export function newMeter(
  items: readonly SharePreviewItem[],
): { fresh: number; total: number } | null {
  if (!items.some((i) => i.group_has !== null && i.group_has !== undefined)) return null
  return { fresh: items.filter((i) => i.group_has === false).length, total: items.length }
}

export interface MetaParts {
  /** Plain text before the names (“3 tables”, “Collection”). */
  lead: string
  /** Table names, set in mono. */
  names: string[]
  /** Plain text after the names (“and 2 more”). */
  tail: string
}

/** The row's meta line: a package's table names are split out so they can be set in mono. */
export function metaParts(item: SharePreviewItem): MetaParts {
  const detail = item.detail ?? ''
  const prefix = item.type === 'collection' ? 'Collection' : item.type === 'table' ? 'Table' : ''
  if (item.type === 'data_package') {
    const m = /^(\d+ tables?) · (.+)$/.exec(detail)
    if (m) {
      const more = /^(.*) and (\d+ more)$/.exec(m[2]!)
      return {
        lead: m[1]!,
        names: (more ? more[1]! : m[2]!).split(', '),
        tail: more ? `and ${more[2]}` : '',
      }
    }
  }
  return { lead: [prefix, detail].filter(Boolean).join(' · '), names: [], tail: '' }
}

/** “3 days ago”; “just now” inside the first hour. */
export function agoText(ms: number, age: string): string {
  return ms < 3_600_000 ? 'just now' : `${age} ago`
}
