import type { ConnectionSource, MyConnections, SourceCredential } from './api'

export type ToolState = 'connected' | 'not_connected' | 'api_key' | 'needs_you'
export type ToolAccess = 'view' | 'change' | null
export type ToolView = 'all' | 'connected' | 'attention'

export type ToolItem = {
  key: string
  kind: 'source' | 'family' | 'credential'
  name: string
  summary: string
  category: string
  slug: string | null
  hasIcon: boolean
  userCount: number | null
  popular: boolean
  access: ToolAccess
  state: ToolState
  reason: string | null
  members: ConnectionSource[]
  credential?: SourceCredential
  offered: boolean
}

export const REASONS = {
  sign_in_again: 'Sign in again',
  setup_incomplete: 'Setup incomplete',
  no_longer_available: 'No longer available to you',
} as const

const FAMILY_NAMES: Record<string, string> = { keboola: 'Keboola projects' }

export const sourceKey = (id: string) => `source:${id}`
const familyKey = (family: string) => `family:${family}`
const credentialKey = (connection: string) => `credential:${connection}`

export function sourceState(source: ConnectionSource): { state: ToolState; reason: string | null } {
  if (source.attention) return { state: 'needs_you', reason: REASONS[source.attention] }
  if (source.has_secret) return { state: 'connected', reason: null }
  return { state: source.auth_kind === 'secret' ? 'api_key' : 'not_connected', reason: null }
}

export const sourceName = (source: ConnectionSource) => source.display_name || source.name

function fromSource(source: ConnectionSource): ToolItem {
  return {
    key: sourceKey(source.id),
    kind: 'source',
    name: sourceName(source),
    summary: source.summary ?? '',
    category: source.category || 'Other',
    slug: source.catalog_slug ?? null,
    hasIcon: source.has_icon ?? false,
    userCount: source.user_count ?? null,
    popular: source.popular ?? false,
    access: source.access_level ?? null,
    ...sourceState(source),
    members: [source],
    offered: source.offered !== false,
  }
}

function familyAccess(members: ConnectionSource[]): ToolAccess {
  if (members.some((m) => m.access_level === 'change')) return 'change'
  if (members.some((m) => m.access_level === 'view')) return 'view'
  return null
}

function fromFamily(family: string, members: ConnectionSource[]): ToolItem {
  const first = fromSource(members[0] as ConnectionSource)
  const states = members.map(sourceState)
  const trouble = states.find((s) => s.state === 'needs_you')
  const connected = states.some((s) => s.state === 'connected')
  return {
    ...first,
    key: familyKey(family),
    kind: 'family',
    name: FAMILY_NAMES[family] ?? first.name,
    access: familyAccess(members),
    state: trouble ? 'needs_you' : connected ? 'connected' : first.state,
    reason: trouble ? trouble.reason : null,
    members,
    offered: true,
  }
}

function fromCredential(credential: SourceCredential): ToolItem {
  return {
    key: credentialKey(credential.connection),
    kind: 'credential',
    name: credential.display_name || credential.label,
    summary: credential.summary ?? '',
    category: credential.category || 'Data',
    slug: credential.connection,
    hasIcon: true,
    userCount: credential.user_count ?? null,
    popular: credential.popular ?? false,
    access: null,
    state: credential.connected ? 'connected' : credential.stored ? 'needs_you' : 'not_connected',
    reason: !credential.connected && credential.stored ? REASONS.sign_in_again : null,
    members: [],
    credential,
    offered: true,
  }
}

export function toToolItems(data: MyConnections): ToolItem[] {
  const families = new Map<string, ConnectionSource[]>()
  const order: (ToolItem | string)[] = []
  for (const source of data.sources) {
    const family = source.offered === false ? null : source.family
    if (!family) {
      order.push(fromSource(source))
      continue
    }
    const members = families.get(family)
    if (members) members.push(source)
    else {
      families.set(family, [source])
      order.push(family)
    }
  }
  const sources = order.map((entry) =>
    typeof entry === 'string' ? fromFamily(entry, families.get(entry) ?? []) : entry,
  )
  return [...data.source_credentials.map(fromCredential), ...sources]
}

export const connectedMembers = (item: ToolItem) =>
  item.members.filter((m) => sourceState(m).state === 'connected').length

export function inView(item: ToolItem, view: ToolView): boolean {
  if (view === 'connected') return item.state === 'connected'
  if (view === 'attention') return item.state === 'needs_you'
  return true
}

export function viewCounts(items: ToolItem[]): Record<ToolView, number> {
  return {
    all: items.length,
    connected: items.filter((i) => inView(i, 'connected')).length,
    attention: items.filter((i) => inView(i, 'attention')).length,
  }
}

export const byName = (a: ToolItem, b: ToolItem) => a.name.localeCompare(b.name)

export const byPopularity = (a: ToolItem, b: ToolItem) =>
  (b.userCount ?? 0) - (a.userCount ?? 0) || byName(a, b)

export const searchText = (item: ToolItem) => [item.name, item.summary, item.category]

export const usedBy = (count: number) =>
  `Used by ${count} ${count === 1 ? 'colleague' : 'colleagues'}`

export const accessText = (access: ToolAccess) =>
  access === 'change' ? 'Can make changes' : access === 'view' ? 'View only' : null

export function findTool(
  items: ToolItem[],
  key: string | undefined,
  source: string | undefined,
): ToolItem | undefined {
  if (key) return items.find((i) => i.key === key)
  if (source) return items.find((i) => i.members.some((m) => m.id === source))
  return undefined
}

export function describedMember(item: ToolItem): ConnectionSource | undefined {
  return item.members.find((m) => m.access_level) ?? item.members[0]
}
