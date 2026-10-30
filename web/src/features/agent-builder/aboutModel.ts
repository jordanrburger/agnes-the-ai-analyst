import type { AgentReach } from '../agents-list/api'
import { possessive } from '../agents-list/reachWords'

export interface ViaGroup {
  name: string
  addedBy: string | null
}

export interface UnavailableTool {
  source: string
  name: string
  reason: string
}

export interface AboutInfo {
  status: 'ready' | 'draft'
  role: string
  ownerName: string | null
  ownerActive: boolean
  viaGroups: ViaGroup[]
  viaEveryone: boolean
  viaEveryoneAddedBy: string | null
  toolsUnavailable: UnavailableTool[]
}

export interface ChatViewer {
  chat_enabled: boolean
  can_chat: boolean
}

export interface Phrase {
  text: string
  strong?: boolean
}

export interface Callout {
  kind: string
  title: string
  body?: string
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

const records = (value: unknown): Record<string, unknown>[] =>
  Array.isArray(value) ? value.filter(isRecord) : []

export function parseAbout(raw: unknown): AboutInfo {
  const row = isRecord(raw) ? raw : {}
  const card = isRecord(row.card) ? row.card : {}
  const owner = isRecord(card.ownership) ? card.ownership : {}
  return {
    status: (text(card.status) || text(row.status)) === 'ready' ? 'ready' : 'draft',
    role: (text(card.role) || text(row.role)).trim(),
    ownerName: text(owner.owner_name).trim() || null,
    ownerActive: owner.owner_active !== false,
    viaGroups: records(owner.via_groups).flatMap((group) =>
      text(group.name) ? [{ name: text(group.name), addedBy: text(group.added_by) || null }] : [],
    ),
    viaEveryone: owner.via_everyone === true,
    viaEveryoneAddedBy: text(owner.via_everyone_added_by) || null,
    toolsUnavailable: records(row.tools_unavailable).map((tool) => ({
      source: text(tool.source_name) || 'A connection',
      name: text(tool.name),
      reason: text(tool.detail) || text(tool.reason) || 'not available',
    })),
  }
}

export const ownerFirstName = (info: AboutInfo): string =>
  info.ownerName?.split(/\s+/)[0] || 'the owner'

export const ownerLabel = (info: AboutInfo): string =>
  info.ownerName ? `${info.ownerName}${info.ownerActive ? '' : ' (deactivated)'}` : ''

const groupNames = (groups: ViaGroup[]): string => {
  const names = groups.map((group) => group.name)
  return names.length <= 2 ? names.join(' and ') : `${names[0]} +${names.length - 1}`
}

export function viaLine(info: AboutInfo): Phrase[] {
  const owner = ownerLabel(info) || 'a colleague'
  const byOwner = info.viaGroups.filter((group) => !group.addedBy)
  const byAdmin = info.viaGroups.filter((group) => group.addedBy)
  if (byOwner.length > 0)
    return [
      { text: 'Shared with you by ' },
      { text: owner, strong: true },
      { text: ' · via ' },
      { text: groupNames(byOwner), strong: true },
    ]
  if (info.viaEveryone && !info.viaEveryoneAddedBy)
    return [{ text: 'Shared with everyone by ' }, { text: owner, strong: true }]
  if (byAdmin.length > 0) {
    const admins = [...new Set(byAdmin.map((group) => group.addedBy ?? ''))]
    return [
      { text: 'Shared with you via ' },
      { text: groupNames(byAdmin), strong: true },
      { text: ' · added by ' },
      admins.length === 1 ? { text: admins[0] ?? '', strong: true } : { text: 'admins' },
    ]
  }
  if (info.viaEveryone && info.viaEveryoneAddedBy)
    return [
      { text: 'Shared with everyone · added by ' },
      { text: info.viaEveryoneAddedBy, strong: true },
    ]
  return [{ text: 'Shared with you by ' }, { text: owner, strong: true }]
}

export function whoLine(info: AboutInfo): string {
  const first = ownerFirstName(info)
  return info.ownerActive
    ? `Only ${first} can change it. Changes ${first} makes reach you right away.`
    : `Nobody can change it while ${first}’s account is deactivated.`
}

export function stateCallouts(info: AboutInfo, viewer: ChatViewer): Callout[] {
  const first = ownerFirstName(info)
  const out: Callout[] = []
  if (!info.ownerActive)
    out.push({
      kind: 'deactivated',
      title: `Paused because ${first} left. An admin can transfer it to someone or delete it.`,
    })
  else if (info.status !== 'ready')
    out.push({
      kind: 'draft',
      title: `${first} is still working on this agent. It may change or stop working.`,
    })
  if (!viewer.chat_enabled)
    out.push({
      kind: 'chat-off',
      title: 'Web chat is off on this instance',
      body: 'Nobody can talk to agents here until an admin turns it on.',
    })
  else if (!viewer.can_chat)
    out.push({
      kind: 'no-chat',
      title: 'None of your groups has web chat yet, so you can’t talk to this agent.',
      body: 'Ask an admin to add one of your groups.',
    })
  return out
}

export function chatBlocked(info: AboutInfo, viewer: ChatViewer): string {
  if (!info.ownerActive) return 'Unavailable while the owner’s account is deactivated.'
  if (!viewer.chat_enabled) return 'Web chat is off on this instance.'
  if (!viewer.can_chat) return 'None of your groups has web chat yet.'
  return ''
}

export const toolsTitle = (count: number): string =>
  count === 1 ? '1 tool isn’t available to you' : `${count} tools aren’t available to you`

export type ReachArea = AgentReach['areas'][number]

const AREA_ORDER = ['data', 'skills', 'connections', 'memory']
const AREA_LABEL: Record<string, string> = {
  data: 'Data',
  skills: 'Skills',
  connections: 'Connections',
  memory: 'Memory',
}

export interface ReachRow {
  area: string
  label: string
  unresolved: boolean
  heading: string | null
  openEnded: boolean
  items: string[]
  hidden: string
  actsAs: { sentence: string; broken: boolean }[]
}

export interface ReachView {
  heading: string
  openNote: string | null
  rows: ReachRow[]
  empty: string | null
  callouts: Callout[]
}

const hiddenText = (area: ReachArea): string => {
  if (area.hidden_label) return area.hidden_label
  if (area.hidden_count)
    return `${area.hidden_count} ${area.hidden_count === 1 ? 'item' : 'items'} you can’t see`
  return ''
}

const order = (area: string) => {
  const at = AREA_ORDER.indexOf(area)
  return at < 0 ? AREA_ORDER.length : at
}

export const REACH_LIMITED = 'It answers with your access, limited to'
export const REACH_PLAIN = 'It answers with your access'
export const REACH_WORDED = 'What it can reach'
export const REACH_LOADING = 'Loading…'
export const REACH_FAILED = 'Couldn’t load what this agent can reach. Reload to try again.'

export function reachView(reach: AgentReach, info: AboutInfo): ReachView {
  const first = ownerFirstName(info)
  const areas = [...reach.areas].sort((a, b) => order(a.area) - order(b.area))
  let lastHeading: string | null = null
  const rows = areas.flatMap((area): ReachRow[] => {
    const items = area.items.map((item) => item.name).filter(Boolean)
    const hidden = hiddenText(area)
    const base = {
      area: area.area,
      label: AREA_LABEL[area.area] ?? area.area,
      openEnded: area.open_ended,
      items,
      hidden,
      actsAs: [],
    }
    if (area.unresolved) return [{ ...base, unresolved: true, heading: null }]
    if (!area.open_ended && items.length === 0 && !hidden) return []
    const repeat = !!area.heading && area.heading === lastHeading
    if (area.heading) lastHeading = area.heading
    return [
      {
        ...base,
        unresolved: false,
        heading: area.heading && !repeat ? area.heading : null,
        openEnded: area.heading ? false : area.open_ended,
        actsAs: area.heading
          ? area.items.flatMap((item) =>
              item.acts_as_owner && item.acts_as_sentence
                ? [
                    {
                      sentence: item.acts_as_sentence,
                      broken: !!item.owner_state && item.owner_state !== 'ok',
                    },
                  ]
                : [],
            )
          : [],
      },
    ]
  })
  const openEnded = areas.some((area) => area.open_ended)
  const worded = areas.some((area) => !!area.heading)
  const nothing = !openEnded && rows.length === 0
  const heading = worded ? REACH_WORDED : openEnded || nothing ? REACH_PLAIN : REACH_LIMITED
  const callouts: Callout[] = []
  const actors = worded ? [] : reach.acts_as_owner.map((actor) => actor.name || 'A connection')
  if (actors.length === 1)
    callouts.push({
      kind: 'acts-as',
      title: `${actors[0]} acts as ${first}`,
      body: `Anything you change in ${actors[0]} through this agent is changed under ${possessive(first)} account.`,
    })
  else if (actors.length > 1)
    callouts.push({
      kind: 'acts-as',
      title: `${actors.join(', ')} act as ${first}`,
      body: `Anything you change in them through this agent is changed under ${possessive(first)} account.`,
    })
  const hiddenActors = reach.acts_as_owner_hidden || 0
  if (hiddenActors > 0)
    callouts.push({
      kind: 'acts-as-hidden',
      title:
        hiddenActors === 1
          ? `1 connection you can’t see acts as ${first}`
          : `${hiddenActors} connections you can’t see act as ${first}`,
      body: `Anything changed through ${hiddenActors === 1 ? 'it is' : 'them is'} changed under ${possessive(first)} account.`,
    })
  return {
    heading,
    openNote: openEnded
      ? `Open-ended: for you, it can use anything you and ${first} can both reach, now or later.`
      : null,
    rows,
    empty:
      rows.length > 0
        ? null
        : info.status === 'ready'
          ? 'Nothing is attached yet, so it can’t read data. It answers from its instructions.'
          : 'Nothing is attached to this agent yet.',
    callouts,
  }
}
