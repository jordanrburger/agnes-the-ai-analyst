import type { components } from '../../api/schema'
import { matchesAllTerms } from '../../patterns/quickFilter'
import type { KnowledgeSource } from './model'
import { pluralize } from '../../patterns/pluralize'

export type PassthroughTool = components['schemas']['PassthroughToolDTO']
export type WalletAccess = components['schemas']['AccessView']
export type MarketplaceItem = components['schemas']['MarketplaceItem']
export type MyConnection = components['schemas']['MyConnectionSource']
export type AgentCredential = components['schemas']['CredentialBindingOut']
export type Toolset = components['schemas']['ToolsetOut']
export type ToolsetTool = components['schemas']['ToolRowOut']
export type WithheldTool = components['schemas']['ToolsetUnavailableTool']
export type DataGap = components['schemas']['DataGap']

export type SignInKind = PassthroughTool['sign_in']
export type SignInMode = 'each_person' | 'owner' | 'owner_only'

export interface ConnectionTool {
  name: string
  mutating: boolean
}

export interface Connection {
  id: string
  name: string
  signIn: SignInKind
  tools: ConnectionTool[]
  purchased: boolean
}

export const KIND_LABEL: Record<KnowledgeSource['kind'], string> = {
  data: 'Data',
  memory: 'Memory',
  file: 'File',
}

export const TYPE_LABEL: Record<MarketplaceItem['type'], string> = {
  plugin: 'Plugin',
  skill: 'Skill',
  agent: 'Agent Template',
}

export const andList = (parts: string[]): string =>
  parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`

const capitalised = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

export function dataGapText(gaps: DataGap[]): string {
  const missing = gaps.filter((gap) => gap.state === 'missing').map((gap) => capitalised(gap.name))
  const locked = gaps.filter((gap) => gap.state !== 'missing').map((gap) => capitalised(gap.name))
  const lines: string[] = []
  if (missing.length)
    lines.push(
      `This template works best with ${andList(missing)} data, which ${missing.length > 1 ? 'aren’t' : 'isn’t'} on this instance. Pick similar data.`,
    )
  if (locked.length)
    lines.push(
      `It also uses ${andList(locked)} data, which you don’t have access to. Ask an admin, or pick similar data.`,
    )
  return lines.join(' ')
}

export function groupConnections(tools: PassthroughTool[], purchased: Connection[]): Connection[] {
  const byId = new Map<string, Connection>()
  for (const tool of tools) {
    const group = byId.get(tool.source_id) ?? {
      id: tool.source_id,
      name: tool.source_name || tool.source_id,
      signIn: tool.sign_in,
      tools: [],
      purchased: false,
    }
    group.tools.push({ name: tool.exposed_name, mutating: tool.mutating })
    byId.set(tool.source_id, group)
  }
  for (const access of purchased) if (!byId.has(access.id)) byId.set(access.id, access)
  return [...byId.values()].sort((a, b) => a.name.localeCompare(b.name))
}

export function purchasedConnections(accesses: WalletAccess[]): Connection[] {
  return accesses
    .filter((access) => access.status === 'active')
    .map((access) => ({
      id: access.mcp_source_id,
      name: `Purchased access: ${access.adapter} (expires ${access.expires_at ? access.expires_at.slice(0, 10) : '?'})`,
      signIn: 'shared',
      purchased: true,
      tools: access.tools.map((name) => ({
        name,
        mutating: access.mutating_tools.includes(name),
      })),
    }))
}

export function mergeMarketplace(
  curated: MarketplaceItem[] | null,
  community: MarketplaceItem[] | null,
): MarketplaceItem[] | null {
  if (curated === null && community === null) return null
  const seen = new Set<string>()
  const out: MarketplaceItem[] = []
  for (const item of [...(curated ?? []), ...(community ?? [])]) {
    if (!item.id || seen.has(item.id)) continue
    seen.add(item.id)
    out.push(item)
  }
  return out.sort(
    (a, b) =>
      Number(b.installed) - Number(a.installed) || (a.name || '').localeCompare(b.name || ''),
  )
}

export function pluginLabel(id: string): string {
  const words = (id.split('/').pop() ?? '')
    .replace(/^(curated|flea)-/, '')
    .replace(/[-_]+/g, ' ')
    .trim()
  return words ? capitalised(words) : 'A plugin'
}

export const writes = (connection: Connection): boolean =>
  connection.tools.some((tool) => tool.mutating)

export function connectionTag(connection: Connection): string {
  if (connection.purchased) return writes(connection) ? 'Spends prepaid credit' : 'Prepaid'
  return writes(connection) ? 'Can change data' : 'Read-only'
}

export function toolsPreview(connection: Connection): string {
  const names = connection.tools.map((tool) => tool.name)
  const extra = names.length > 6 ? ` +${names.length - 6} more` : ''
  return names.slice(0, 6).join(', ') + extra
}

export function connectionNote(connection: Connection): string | null {
  if (connection.purchased)
    return `Prepaid access bought with the Agent Wallet. ${writes(connection) ? 'Some tools run paid actions at the Merchant and use up the access’s prepaid credit, without asking first. ' : ''}It uses the access’s own credential, never yours.`
  return writes(connection)
    ? 'Some tools change data in the connected system — your admin has to allow writes for your groups, otherwise the agent gets the read-only ones.'
    : null
}

export interface UnknownRow {
  name: string
  state: string
  description?: string
  action?: { label: string; href: string }
}

const GONE_OR_UNSHARED =
  'It was removed, or it’s no longer shared with you, so the agent can’t use it. Remove it, or ask an admin to share it again.'

export function unknownKnowledge(
  id: string,
  { owned, attachedNames }: { owned: boolean; attachedNames: Record<string, string> },
): UnknownRow {
  if (!owned)
    return {
      name: 'Data you can’t see',
      state: 'Not available to you',
      description: 'It’s attached, but you don’t have access to it. The owner can say what it is.',
    }
  const name = attachedNames[id]
  if (name !== undefined)
    return {
      name,
      state: 'Not shared with you',
      description:
        'It’s still attached, but you can’t see it any more, so the agent can’t use it either. Ask an admin to share it with you again, or remove it.',
    }
  return {
    name: 'A deleted source',
    state: 'Deleted',
    description: 'It was deleted, so the agent can’t use it. Remove it to tidy up.',
  }
}

export function knowledgeCount(
  ids: string[],
  {
    owned,
    pool,
    attachedNames,
  }: {
    owned: boolean
    pool: KnowledgeSource[]
    attachedNames: Record<string, string>
  },
): number {
  if (!owned) return ids.length
  return ids.filter((id) => pool.some((source) => source.id === id) || id in attachedNames).length
}

export function unknownPlugin(id: string, loading: boolean, partial = false): UnknownRow {
  if (loading) return { name: pluginLabel(id), state: 'Loading' }
  if (partial)
    return {
      name: pluginLabel(id),
      state: 'Not checked',
      description:
        'Part of the marketplace could not load, so this could not be checked — try reloading the page.',
    }
  return {
    name: pluginLabel(id),
    state: 'Not available',
    description: GONE_OR_UNSHARED,
  }
}

export function unknownConnection(id: string, mine: MyConnection[] | null | 'failed'): UnknownRow {
  if (mine === null) return { name: 'Connection', state: 'Loading' }
  if (mine === 'failed')
    return {
      name: 'Connection',
      state: 'Not checked',
      description: 'Could not check this connection right now — try reloading the page.',
    }
  const source = mine.find((entry) => entry.id === id)
  if (!source)
    return {
      name: 'A connection you can’t see',
      state: 'Not available',
      description: GONE_OR_UNSHARED,
    }
  const label = source.name || 'it'
  if (!source.has_secret) {
    const href =
      source.auth_kind === 'oauth'
        ? `/api/mcp/sources/${encodeURIComponent(source.id)}/oauth/authorize`
        : '/settings/connections'
    return source.stored
      ? {
          name: source.name || id,
          state: 'Sign-in expired',
          description: `Your sign-in to ${label} expired, so the agent can’t use it until you reconnect.`,
          action: { label: 'Reconnect', href },
        }
      : {
          name: source.name || id,
          state: 'Sign in needed',
          description: `Sign in to ${label} so the agent can use it.`,
          action: { label: 'Sign in', href },
        }
  }
  return {
    name: source.name || id,
    state: 'No tools for you',
    description:
      'You’re signed in, but none of its tools are available to you right now. Ask an admin which tools your groups can use.',
  }
}

export const withheldFor = (withheld: WithheldTool[], sourceId: string | null): WithheldTool[] =>
  withheld.filter((tool) => (tool.source_id || null) === sourceId)

export const withheldLine = (tool: WithheldTool): string =>
  `${tool.name || 'a tool'} — ${tool.detail || tool.reason || ''}`

export interface ToolsHealth {
  tools_check?: 'ok' | 'failed' | 'not_supported' | null
  tools_unavailable: WithheldTool[]
  tools_limited: number
  tools_hidden_unavailable: number
}

export function toolsHealthLine(health: ToolsHealth): string | null {
  if (health.tools_check === 'failed')
    return 'Couldn’t check which connected tools work, so some may fail when it runs.'
  if (health.tools_check === 'not_supported' && health.tools_unavailable.length === 0)
    return 'Tool availability not checked for this engine'
  const unavailable = health.tools_unavailable.length
  const parts: string[] = []
  if (unavailable)
    parts.push(
      pluralize(unavailable, "tool isn't available to you", "tools aren't available to you"),
    )
  if (health.tools_limited)
    parts.push(`${pluralize(health.tools_limited, 'tool is', 'tools are')} limited`)
  if (health.tools_hidden_unavailable)
    parts.push(`${health.tools_hidden_unavailable} more unavailable`)
  return parts.length ? parts.join('; ') : null
}

export const signInModeOf = (modes: Record<string, string>, sourceId: string): SignInMode => {
  const mode = modes[sourceId]
  return mode === 'owner' || mode === 'owner_only' ? mode : 'each_person'
}

export function withSignInMode(
  modes: Record<string, string>,
  sourceId: string,
  mode: SignInMode,
): Record<string, string> {
  const rest = Object.fromEntries(Object.entries(modes).filter(([key]) => key !== sourceId))
  return mode === 'each_person' ? rest : { ...rest, [sourceId]: mode }
}

export interface SignInOption {
  mode: SignInMode
  title: string
  tag?: string
  description: string
}

export function signInOptions(name: string): SignInOption[] {
  return [
    {
      mode: 'each_person',
      title: 'Their own account',
      tag: 'Recommended',
      description: `Each person signs in to ${name} themselves. Nobody acts as you, and they reach only what they could reach anyway.`,
    },
    {
      mode: 'owner',
      title: 'My account',
      description: `They act as you in ${name}: they see what you see, and whatever they change is changed in your name. Pick it only when they need your data.`,
    },
    {
      mode: 'owner_only',
      title: 'Nobody else',
      description: `Only you get ${name}’s tools in this agent. Others can still use the agent, just without them — unless you give the agent a token of its own.`,
    },
  ]
}

export function connectionSettingsHref(sourceId: string, pluginsNav: boolean): string {
  const sel = encodeURIComponent(`mcp_source:${sourceId}`)
  return pluginsNav ? `/plugins?sel=${sel}` : `/library?view=connections&sel=${sel}`
}

export function credentialErrorText(detail: unknown, fallback: string): string {
  if (typeof detail === 'string' && detail) return detail
  if (typeof detail === 'object' && detail !== null && 'message' in detail) {
    const message = detail.message
    if (typeof message === 'string' && message) return message
  }
  return fallback
}

export const knowledgeMatches = (source: KnowledgeSource, term: string): boolean =>
  matchesAllTerms([source.name, source.description, KIND_LABEL[source.kind]], term)

export const pluginMatches = (item: MarketplaceItem, term: string): boolean =>
  matchesAllTerms(
    [item.name, item.description ?? '', item.category ?? '', item.type, TYPE_LABEL[item.type]],
    term,
  )

export const connectionMatches = (connection: Connection, term: string): boolean =>
  matchesAllTerms(
    [connection.name, 'connection mcp', ...connection.tools.map((tool) => tool.name)],
    term,
  )

export interface SurfaceDef {
  id: string
  name: string
  hint: string
  base?: boolean
}

export const SURFACE_DEFS: SurfaceDef[] = [
  { id: 'web', name: 'Web chat', hint: 'The chat on this site', base: true },
  { id: 'slack', name: 'Slack', hint: 'As a Slack app in your workspace' },
  { id: 'telegram', name: 'Telegram', hint: 'As a Telegram bot' },
  {
    id: 'cli',
    name: 'Claude Code / CLI',
    hint: 'In analyst workspaces via agnes',
  },
  { id: 'mcp', name: 'MCP', hint: 'As a tool server for other AI clients' },
]

export const plannedSurfaces = (surfaces: Record<string, boolean>): number =>
  SURFACE_DEFS.filter((def) => !def.base && surfaces[def.id]).length

export function surfaceSummary(surfaces: Record<string, boolean>): string {
  const planned = plannedSurfaces(surfaces)
  return `Web chat${planned ? ` · ${planned} planned` : ''}`
}

export const toggled = (ids: string[], id: string): string[] =>
  ids.includes(id) ? ids.filter((entry) => entry !== id) : [...ids, id]

const LISTING_PREFIX: Record<MarketplaceItem['source'], string> = {
  curated: 'curated-',
  flea: 'flea-',
}

const scopeId = (item: MarketplaceItem): string => {
  const prefix = LISTING_PREFIX[item.source]
  return item.id.startsWith(prefix) ? item.id.slice(prefix.length) : item.id
}

export const scopeIds = (pool: readonly MarketplaceItem[]): ReadonlySet<string> =>
  new Set(pool.map(scopeId))

export const pluginIds = (item: MarketplaceItem, taken: ReadonlySet<string>): string[] => {
  const scoped = scopeId(item)
  return scoped === item.id || taken.has(item.id) ? [scoped] : [item.id, scoped]
}

export const holdsPlugin = (
  attached: readonly string[],
  item: MarketplaceItem,
  taken: ReadonlySet<string>,
): boolean => pluginIds(item, taken).some((id) => attached.includes(id))

export const pluginToggled = (
  attached: string[],
  item: MarketplaceItem,
  taken: ReadonlySet<string>,
): string[] => {
  const ids = pluginIds(item, taken)
  return ids.some((id) => attached.includes(id))
    ? attached.filter((entry) => !ids.includes(entry))
    : [...attached, ...ids.slice(0, 1)]
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const optionalText = (value: unknown): string | null => (typeof value === 'string' ? value : null)

const count = (value: unknown): number =>
  Array.isArray(value) ? value.length : typeof value === 'number' ? value : 0

export function parseToolsHealth(raw: unknown): ToolsHealth {
  const row = isObject(raw) ? raw : {}
  const check = row.tools_check
  return {
    tools_check: check === 'ok' || check === 'failed' || check === 'not_supported' ? check : null,
    tools_unavailable: Array.isArray(row.tools_unavailable)
      ? row.tools_unavailable.filter(isObject).map((tool) => ({
          name: optionalText(tool.name),
          detail: optionalText(tool.detail),
          reason: optionalText(tool.reason),
          source_id: optionalText(tool.source_id),
          source_name: optionalText(tool.source_name),
          tool_id: optionalText(tool.tool_id),
        }))
      : [],
    tools_limited: count(row.tools_limited),
    tools_hidden_unavailable: count(row.tools_hidden_unavailable),
  }
}
