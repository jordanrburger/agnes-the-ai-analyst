import { firstName } from '../admin-agents/PendingBlock'
import type {
  AdminAgentPendingShare,
  AdminAgentRow,
  SharePreview,
  SharePreviewItem,
} from '../admin-agents/types'
import { audienceName, type ShareRequest } from './requests'

export type Severity = NonNullable<AdminAgentPendingShare['severity']>
export const SEVERITIES: readonly Severity[] = ['high', 'review', 'low', 'blocked']
export const SEVERITY_LABEL: Record<Severity, string> = {
  high: 'High',
  review: 'Review',
  low: 'Low',
  blocked: 'Blocked',
}

/** “A”, “A and B”, “A, B and C”. */
export function listNames(names: readonly string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** Up to three names, then “and N more”: a line stays short. */
export function someNames(names: readonly string[]): string {
  return names.length <= 3
    ? listNames(names)
    : listNames([...names.slice(0, 2), `${names.length - 2} more`])
}

/** “Dana’s”, or “the owner’s” when the owner has no name. */
export function possessive(owner: string): string {
  return owner === 'the owner' ? 'the owner’s' : `${owner}’s`
}

export const plural = (n: number, one: string, many: string): string =>
  `${n} ${n === 1 ? one : many}`

// ---------------------------------------------------------------------------
// The “If you approve” lines: one source for the panel and the confirm dialog.
// ---------------------------------------------------------------------------

export type Tone = 'risk' | 'warn' | null
export type LineIcon = 'users' | 'globe' | 'grow' | 'key' | 'lock' | 'eye' | 'pen' | 'plus'

/** A run of text; `bold` marks the part that carries the number or the name. */
export interface Seg {
  text: string
  bold?: boolean
}

export interface SummaryLine {
  key: 'who' | 'scope' | 'login' | 'change' | 'new'
  label: string
  icon: LineIcon
  /** Colours the icon and the key only: danger for high reasons, warning for review ones. */
  tone: Tone
  segs: Seg[]
}

type Summary = SharePreview['summary']

const bold = (text: string): Seg => ({ text, bold: true })
const plain = (text: string): Seg => ({ text })

function ownerOf(row: AdminAgentRow) {
  const name = firstName(row.owner_name)
  return { name, poss: possessive(name) }
}

function whoLine(item: ShareRequest, summary: Summary | undefined, reasons: string[]): SummaryLine {
  const { request } = item
  const group = audienceName(request)
  const people = summary ? summary.who.people : request.member_count
  const n = typeof people === 'number' ? people : null
  let segs: Seg[]
  if (request.is_everyone) {
    segs = [
      bold(n === null ? 'Everyone' : `Everyone: ${plural(n, 'person', 'people')}`),
      plain(', and every person who joins later'),
    ]
  } else if (n === 0) {
    segs = [bold('No one'), plain(` in ${group} yet, and anyone added later`)]
  } else {
    segs = [
      bold(n === null ? 'People' : plural(n, 'person', 'people')),
      plain(` in ${group}, and anyone added later`),
    ]
  }
  return {
    key: 'who',
    label: 'Who',
    icon: request.is_everyone ? 'globe' : 'users',
    tone: reasons.includes('everyone') ? 'risk' : null,
    segs,
  }
}

function scopeLine(
  item: ShareRequest,
  areas: readonly string[],
  fresh: number | null | undefined,
  reasons: string[],
): SummaryLine {
  const { poss } = ownerOf(item.row)
  const group = audienceName(item.request)
  const segs = [bold(`All of ${poss} ${listNames(areas)}.`), plain(` Grows with ${poss} access.`)]
  if (!item.request.is_everyone && fresh && fresh > 0)
    segs.push(plain(` ${fresh} new for ${group}.`))
  return {
    key: 'scope',
    label: 'Scope',
    icon: 'grow',
    tone: reasons.includes('open_data') || reasons.includes('open_connections') ? 'risk' : null,
    segs,
  }
}

function loginLine(item: ShareRequest, summary: Summary, reasons: string[]): SummaryLine {
  const { name } = ownerOf(item.row)
  const group = audienceName(item.request)
  const login = summary.whose_login
  if (login.owner_connections.length > 0) {
    const names = login.owner_connections
    return {
      key: 'login',
      label: 'Whose login',
      icon: 'key',
      tone: reasons.includes('writes_as_owner')
        ? 'risk'
        : reasons.includes('acts_as_owner')
          ? 'warn'
          : null,
      segs: [
        bold(`${someNames(names)} ${names.length === 1 ? 'runs' : 'run'} as ${name}.`),
        plain(` ${group} can do there what ${name} can.`),
      ],
    }
  }
  const parts: string[] = []
  if (!login.known) parts.push('Couldn’t be checked.')
  else {
    if (login.each_person) parts.push('Each person’s own login.')
    if (login.shared_connections.length > 0)
      parts.push(
        `${someNames(login.shared_connections)} ${login.shared_connections.length === 1 ? 'uses a shared service login' : 'use shared service logins'}.`,
      )
    if (parts.length === 0) parts.push('No connections.')
  }
  return {
    key: 'login',
    label: 'Whose login',
    icon: 'lock',
    tone: null,
    segs: [plain(parts.join(' '))],
  }
}

function changeLine(summary: Summary, reasons: string[]): SummaryLine {
  const tools = summary.can_change
  if (tools === null || tools === undefined)
    return {
      key: 'change',
      label: 'Can change',
      icon: 'eye',
      tone: null,
      segs: [plain('Couldn’t be checked.')],
    }
  if (tools.length === 0)
    return {
      key: 'change',
      label: 'Can change',
      icon: 'eye',
      tone: null,
      segs: [plain('Nothing. Everything is read-only.')],
    }
  return {
    key: 'change',
    label: 'Can change',
    icon: 'pen',
    tone: reasons.includes('writes_as_owner')
      ? 'risk'
      : reasons.includes('can_change_data')
        ? 'warn'
        : null,
    segs: [bold(someNames(tools))],
  }
}

function newLine(item: ShareRequest, summary: Summary): SummaryLine {
  const na = summary.new_access
  const group = audienceName(item.request)
  const memory = na.memory_count > 0 ? `, plus ${na.memory_count} memory` : ''
  const base = { icon: 'plus', tone: null } as const
  if (item.request.is_everyone)
    return {
      ...base,
      key: 'new',
      label: 'Reaches',
      segs:
        na.total_count === 0
          ? [plain(`Nothing attached yet${memory}`)]
          : [bold(plural(na.total_count, 'thing', 'things')), plain(` it uses today${memory}`)],
    }
  if (na.new_count === null || na.new_count === undefined)
    return {
      ...base,
      key: 'new',
      label: 'New access',
      segs: [
        plain(na.total_count === 0 ? `Nothing attached yet${memory}` : 'Couldn’t be checked.'),
      ],
    }
  if (na.new_count === 0)
    return {
      ...base,
      key: 'new',
      label: 'New access',
      segs: [
        bold('Nothing new.'),
        plain(
          ` ${group} already has everything it uses${na.memory_count > 0 ? `; ${na.memory_count} memory can’t be checked` : ''}`,
        ),
      ],
    }
  return {
    ...base,
    key: 'new',
    label: 'New access',
    segs: [
      bold(plural(na.new_count, 'thing', 'things')),
      plain(` they can’t reach today${memory}`),
    ],
  }
}

/** The lines, in a fixed order: who, (scope when open-ended), whose login, can change, then
    new access. Without the preview, only what the inventory row already says. */
export function summaryLines(item: ShareRequest, preview: SharePreview | undefined): SummaryLine[] {
  const reasons = preview?.severity_reasons ?? item.request.severity_reasons ?? []
  const summary = preview?.summary
  const lines: SummaryLine[] = [whoLine(item, summary, reasons)]
  const { reach } = item.row
  const openAreas: string[] = summary
    ? summary.new_access.open_areas
    : [
        reach.tables_mode === 'all' ? 'data' : '',
        reach.plugins_mode === 'all' ? 'skills' : '',
        reach.connections_mode === 'all' ? 'connections' : '',
        reach.memory_mode === 'all' ? 'memory' : '',
      ].filter(Boolean)
  const open = openAreas.length > 0
  if (open) lines.push(scopeLine(item, openAreas, summary?.new_access.new_count, reasons))
  if (!summary) return lines
  lines.push(loginLine(item, summary, reasons), changeLine(summary, reasons))
  if (!open) lines.push(newLine(item, summary))
  return lines
}

/** The sentence under “Nothing changes for {Group}”. */
export function lowSentence(summary: Summary): string {
  const na = summary.new_access
  const people = summary.who.people
  const out: string[] = []
  if (typeof people === 'number') out.push(`${plural(people, 'person', 'people')}.`)
  if (na.total_count === 0) out.push('It has nothing attached yet.')
  else {
    const own =
      summary.whose_login.each_person && summary.whose_login.shared_connections.length === 0
    out.push(
      `They already have all ${plural(na.total_count, 'thing', 'things')} it uses${own ? ', under their own logins' : ''}.`,
    )
  }
  if (summary.can_change && summary.can_change.length === 0) out.push('Read-only.')
  if (na.memory_count > 0) out.push(`${na.memory_count} memory can’t be checked.`)
  return out.join(' ')
}

/** The word typed to confirm a high-severity approval. */
export function confirmWord(
  request: Pick<AdminAgentPendingShare, 'group' | 'is_everyone'>,
): string {
  return request.is_everyone ? 'everyone' : request.group
}

// ---------------------------------------------------------------------------
// The list of new things.
// ---------------------------------------------------------------------------

const isRisky = (i: SharePreviewItem) => !!(i.acts_as_owner || i.can_change_data)
const byName = (a: SharePreviewItem, b: SharePreviewItem) =>
  a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' })

/** Risky first, then alphabetical: one flat list, no area headers. */
export function sortItems(rows: readonly SharePreviewItem[]): SharePreviewItem[] {
  return [...rows].sort((a, b) => Number(isRisky(b)) - Number(isRisky(a)) || byName(a, b))
}

export const isOpenEnded = (preview: SharePreview): boolean =>
  preview.is_everyone || preview.summary.new_access.open_ended

export interface Tier2 {
  /** “New for Sales Ops”, or “What it reaches today” when the request is open-ended. */
  heading: string
  count: number
  items: SharePreviewItem[]
  /** Rows the server did not send (an open area cut at its display cap). */
  unlisted: number
}

export function tier2(preview: SharePreview, group: string): Tier2 {
  const na = preview.summary.new_access
  const rows = preview.items.filter((i) => i.type !== 'memory_domain')
  if (isOpenEnded(preview)) {
    return {
      heading: 'What it reaches today',
      count: na.total_count,
      items: sortItems(rows),
      unlisted: Math.max(0, na.total_count - rows.length),
    }
  }
  const fresh = rows.filter((i) => i.group_has === false)
  return {
    heading: `New for ${group}`,
    count: na.new_count ?? fresh.length,
    items: sortItems(fresh),
    unlisted: 0,
  }
}

/** Already held by the group (never for Everyone). */
export function alreadyTheirs(preview: SharePreview): SharePreviewItem[] {
  return sortItems(preview.items.filter((i) => i.type !== 'memory_domain' && i.group_has === true))
}

/** What cannot be checked for the group: memory, and anything the grants read could not tell. */
export function uncheckedItems(preview: SharePreview): SharePreviewItem[] {
  return sortItems(
    preview.items.filter(
      (i) => i.type === 'memory_domain' || (!preview.is_everyone && i.group_has == null),
    ),
  )
}

export const TYPE_WORD: Record<SharePreviewItem['type'], string> = {
  data_package: 'Data',
  table: 'Data',
  collection: 'Collection',
  memory_domain: 'Memory',
  skill: 'Skill',
  connection: 'Connection',
}

export function naturalSort(names: readonly string[]): string[] {
  return [...names].sort((a, b) =>
    a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }),
  )
}

export interface ItemMeta {
  /** Risk words, shown in the danger colour at the start of the line. */
  risks: string[]
  text: string
}

/** The row's meta line: a package names its first three tables, a connection says whose login
    and how many tools. */
export function itemMeta(item: SharePreviewItem, owner: string): ItemMeta {
  const risks: string[] = []
  if (item.acts_as_owner) risks.push(`As ${owner}`)
  if (item.can_change_data) risks.push('Changes data')
  const parts: string[] = []
  if (item.type === 'data_package' && item.tables && item.tables.length > 0) {
    const names = naturalSort(item.tables)
    const n = item.table_count ?? names.length
    const shown = names.slice(0, 3).join(', ')
    parts.push(`${plural(n, 'table', 'tables')}: ${shown}${n > 3 ? ` and ${n - 3} more` : ''}`)
  } else if (item.detail) parts.push(item.detail)
  if (item.type === 'connection') {
    if (item.uses_own_login_today) parts.push('they use it today as themselves')
    else if (item.shared_login) parts.push('shared login')
  }
  return { risks, text: parts.join(' · ') }
}

// ---------------------------------------------------------------------------
// People in a group.
// ---------------------------------------------------------------------------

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
  /** Active members other than the owner: the number the Who line shows. */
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

/** The most rows the new list shows before “Show all”. */
export const TIER2_SHOWN = 8

/** “3 days ago”; “just now” inside the first hour. */
export function agoText(ms: number, age: string): string {
  return ms < 3_600_000 ? 'just now' : `${age} ago`
}
