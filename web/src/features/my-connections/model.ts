import type { SignInState } from '../../patterns'
import type { ConnectionSource, MyConnections, SourceCredential } from './api'
import { pluralize } from '../../patterns/pluralize'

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
  signIn: SignInState | null
  anyConnected: boolean
  anyExpired: boolean
  reason: string | null
  members: ConnectionSource[]
  credential?: SourceCredential
  offered: boolean
}

const REASONS = {
  setup_incomplete: 'Setup incomplete',
  no_longer_available: 'No longer available to you',
} as const

const FAMILY_NAMES: Record<string, string> = { keboola: 'Keboola projects' }

export const sourceKey = (id: string) => `source:${id}`
const familyKey = (family: string) => `family:${family}`
const credentialKey = (connection: string) => `credential:${connection}`

export function sourceSignIn(source: ConnectionSource): SignInState | null {
  if (source.attention === 'no_longer_available') return null
  if (source.attention === 'sign_in_again') return 'expired'
  if (source.has_secret) return 'connected'
  return source.stored ? 'expired' : 'needed'
}

export function sourceReason(source: ConnectionSource): string | null {
  if (source.attention === 'setup_incomplete' || source.attention === 'no_longer_available')
    return REASONS[source.attention]
  return null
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
    signIn: sourceSignIn(source),
    anyConnected: sourceSignIn(source) === 'connected',
    anyExpired: sourceSignIn(source) === 'expired',
    reason: sourceReason(source),
    members: [source],
    offered: source.offered !== false,
  }
}

function familyAccess(members: ConnectionSource[]): ToolAccess {
  if (members.some((m) => m.access_level === 'change')) return 'change'
  if (members.some((m) => m.access_level === 'view')) return 'view'
  return null
}

function familySignIn(members: ConnectionSource[]): SignInState | null {
  const states = members.map(sourceSignIn)
  if (states.includes('expired')) return 'expired'
  if (states.includes('connected')) return 'connected'
  return states.includes('needed') ? 'needed' : null
}

function fromFamily(family: string, members: ConnectionSource[]): ToolItem {
  const first = fromSource(members[0] as ConnectionSource)
  return {
    ...first,
    key: familyKey(family),
    kind: 'family',
    name: FAMILY_NAMES[family] ?? first.name,
    access: familyAccess(members),
    signIn: familySignIn(members),
    anyConnected: members.some((m) => sourceSignIn(m) === 'connected'),
    anyExpired: members.some((m) => sourceSignIn(m) === 'expired'),
    reason: members.map(sourceReason).find((reason) => reason !== null) ?? null,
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
    signIn: credential.connected ? 'connected' : credential.stored ? 'expired' : 'needed',
    anyConnected: credential.connected,
    anyExpired: !credential.connected && credential.stored,
    reason: null,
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
  item.members.filter((m) => sourceSignIn(m) === 'connected').length

export const needsYou = (item: ToolItem) => item.anyExpired

export function inView(item: ToolItem, view: ToolView): boolean {
  if (view === 'connected') return item.anyConnected
  if (view === 'attention') return needsYou(item)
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

export const usedBy = (count: number) => `Used by ${pluralize(count, 'colleague')}`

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
