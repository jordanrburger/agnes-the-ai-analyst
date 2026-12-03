import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { STATUS_EVENTS } from '../artifact-detail/settings'
import { currentBrand } from '../../brand'

export type WatchChannel = components['schemas']['WatchChannel']
export type WatchChannelsResponse = components['schemas']['WatchChannelsResponse']
export type WatchChannelCreate = components['schemas']['WatchChannelCreate']
export type WatchEvent = 'version' | 'comment' | 'read' | 'expiry'
export type ChannelKind = 'agent' | 'url'
export type Surface = 'agnes' | 'telegram' | 'slack' | 'google_chat'
export type PushSurface = Exclude<Surface, 'agnes'>
export type SurfaceState = 'ready' | 'not_linked' | 'not_reachable' | 'not_configured'

export interface WatcherAgent {
  id: string
  name: string
}

interface AgentRow {
  id: string
  name?: string | null
  slug?: string | null
  status?: string | null
}

export const WATCH_CHANNEL_KEYS = {
  channels: ['artifacts-filters', 'watch-channels'] as const,
  agents: ['artifacts-filters', 'watch-agents'] as const,
}

export const NEW_CHANNEL = '__new'

export const AUTH_HEADER_HELP =
  'For receivers that need their own key, for example Authorization: Bearer … Stored encrypted and never shown again.'

export function authHeaderFrom(
  name: string,
  value: string,
): { name: string; value: string } | null {
  const n = name.trim()
  if (!n && !value.trim()) return null
  if (!n || !value.trim())
    throw new Error('Fill in both the auth header name and its value, or leave both empty.')
  return { name: n, value }
}

export const DEFAULT_INSTRUCTION =
  'When an artifact I watch changes, read the change, tell me in two sentences what changed and whether it affects me.'

export const WATCHER_ROLE = 'Keeps an eye on the artifacts I watch and tells me what changed.'

export const surfaceLabels = (brand: string): Record<Surface, string> => ({
  agnes: brand,
  telegram: 'Telegram',
  slack: 'Slack',
  google_chat: 'Google Chat',
})

export const surfaceReady = (brand: string): Record<PushSurface, string> => ({
  telegram: `A message from the ${brand} bot.`,
  slack: `A direct message from the ${brand} app.`,
  google_chat: `A direct message from the ${brand} Chat app.`,
})

export const SURFACE_NOT_LINKED: Record<PushSurface, { text: string; href: string | null }> = {
  telegram: { text: 'Connect Telegram in Settings', href: '/settings/notifications' },
  slack: { text: 'Connect Slack: run /agnes link in Slack', href: null },
  google_chat: {
    text: 'Turn on Google Chat messages in Settings',
    href: '/settings/notifications',
  },
}

export const GOOGLE_CHAT_OFF = 'Google Chat is turned off on this instance.'

export const surfaceNotReachable = (brand: string) =>
  `${brand} can't reach you in Google Chat. Ask your admin to check the Google Chat setup.`

export const SURFACE_NOT_CONFIGURED: Record<PushSurface, string> = {
  telegram: "Telegram isn't set up on this instance.",
  slack: "Slack isn't set up on this instance.",
  google_chat: "Google Chat isn't set up on this instance.",
}

export function pushSurfaces(
  status: WatchChannelsResponse['surface_status'] | undefined,
  current: Surface,
): PushSurface[] {
  return status?.google_chat || current === 'google_chat'
    ? ['telegram', 'slack', 'google_chat']
    : ['telegram', 'slack']
}

export const DIGEST_ITEMS = [
  { value: '0', label: 'Immediately' },
  { value: '15', label: 'A summary every 15 minutes' },
  { value: '60', label: 'Hourly' },
  { value: '1440', label: 'Daily' },
]

const DIGEST_LABELS: Record<number, string> = {
  0: 'immediately',
  15: 'a summary every 15 minutes',
  60: 'hourly',
  1440: 'daily',
}

export const WATCH_EVENTS: { value: WatchEvent; title: string; description: string }[] = [
  { value: 'version', title: 'New version', description: 'The owner published a new version.' },
  { value: 'comment', title: 'New comment', description: 'Someone left a note on a passage.' },
  { value: 'read', title: 'Read', description: 'Someone opened it.' },
  {
    value: 'expiry',
    title: 'Expiry',
    description: 'It is about to expire, or has expired — timed by the reminder under Lifecycle.',
  },
]

const MANAGER_EVENTS: readonly WatchEvent[] = ['read', 'expiry']

export function watchEventsFor(canManage: boolean, statusOn = true): typeof WATCH_EVENTS {
  return WATCH_EVENTS.filter(
    (e) =>
      (canManage || !MANAGER_EVENTS.includes(e.value)) && (statusOn || !STATUS_EVENTS.has(e.value)),
  )
}

export function digestLabel(minutes: number | null | undefined): string {
  return DIGEST_LABELS[minutes ?? 0] ?? `every ${minutes} min`
}

export type AgentNames = Record<string, string>

export function agentLabel(
  row: { agent_id?: string | null; agent_slug?: string | null },
  names: AgentNames = {},
): string {
  const name = row.agent_id ? names[row.agent_id] : undefined
  if (name) return name
  const slug = (row.agent_slug ?? '').replace(/[-_]+/g, ' ').trim()
  return slug ? slug.charAt(0).toUpperCase() + slug.slice(1) : 'your agent'
}

export function surfaceLabel(deliverTo: string | null | undefined): string {
  const known = Object.entries(surfaceLabels(currentBrand().full)).find(
    ([key]) => key === deliverTo,
  )
  return known ? known[1] : (deliverTo ?? '')
}

export function describeChannel(c: WatchChannel, names: AgentNames = {}): string {
  const target =
    c.target_kind === 'agent'
      ? `${agentLabel(c, names)} → ${surfaceLabel(c.deliver_to)}`
      : `a signed POST to ${c.url || 'your URL'}`
  const header =
    c.auth_header_set && c.auth_header_name ? `, auth header ${c.auth_header_name}` : ''
  return `${target}${header}, ${digestLabel(c.digest_minutes)}`
}

export function channelItems(
  channels: WatchChannel[],
  defaultId: string | null | undefined,
): { value: string; label: string }[] {
  return [
    ...channels.map((c) => ({
      value: c.id,
      label: `${c.name ?? ''}${c.id === defaultId ? ' (default)' : ''}`,
    })),
    { value: NEW_CHANNEL, label: 'Set up a new one…' },
  ]
}

export function initialChannel(
  channels: WatchChannel[],
  defaultId: string | null | undefined,
  taken: ReadonlySet<string>,
): string {
  const free = channels.filter((c) => !taken.has(c.id))
  if (defaultId && free.some((c) => c.id === defaultId)) return defaultId
  return free[0]?.id ?? NEW_CHANNEL
}

export function suggestName(kind: ChannelKind, channels: WatchChannel[]): string {
  const base = kind === 'agent' ? 'Artifact watcher' : 'My URL'
  const names = new Set(channels.map((c) => c.name))
  let name = base
  for (let i = 2; names.has(name); i++) name = `${base} ${i}`
  return name
}

export function surfaceState(
  status: WatchChannelsResponse['surface_status'] | undefined,
  surface: Surface,
): SurfaceState {
  const state = status?.[surface]
  if (state === 'ready' || state === 'not_linked' || state === 'not_reachable') return state
  return surface === 'agnes' ? 'ready' : 'not_configured'
}

export function watchErrorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    const d = error.detail
    if (d && typeof d === 'object' && !Array.isArray(d)) {
      const o = d as { message?: unknown; hint?: unknown }
      const head = (typeof o.message === 'string' && o.message) || fallback
      return typeof o.hint === 'string' && o.hint ? `${head} (${o.hint})` : head
    }
    if (typeof d === 'string' && d) return d
    if (Array.isArray(d)) return fallback
    return `${fallback} (HTTP ${error.status})`
  }
  return error instanceof Error ? error.message : String(error)
}

function isSlugTaken(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 409) return false
  const d = error.detail as { error?: unknown; code?: unknown } | undefined
  return d?.error === 'slug_taken' || d?.code === 'slug_taken'
}

const artifactPath = (id: string) => ({ params: { path: { artifact_id: id } } as never })
const channelPath = (id: string) => ({ params: { path: { channel_id: id } } })

export function watchChannelApi(api: ApiClient) {
  return {
    channels: (): Promise<WatchChannelsResponse> =>
      unwrap(api.GET('/api/me/artifact-watch-channels')),
    agents: async (): Promise<WatcherAgent[]> => {
      const body = (await unwrap(
        api.GET('/api/v1/agents', { params: { query: { runnable: true } } }),
      )) as { data?: AgentRow[] }
      return (body.data ?? [])
        .filter((a) => a.status !== 'scratch')
        .map((a) => ({ id: a.id, name: a.name || a.slug || a.id }))
    },
    createAgent: async (instructions: string): Promise<WatcherAgent> => {
      for (let i = 1; i <= 5; i++) {
        const name = i === 1 ? 'Artifact watcher' : `Artifact watcher ${i}`
        try {
          const created = (await unwrap(
            api.POST('/api/v1/agents', {
              body: { name, role: WATCHER_ROLE, instructions, tone: 'concise', status: 'ready' },
            }),
          )) as AgentRow
          return { id: created.id, name: created.name || 'Artifact watcher' }
        } catch (error) {
          if (!isSlugTaken(error))
            throw new Error(watchErrorText(error, 'Could not create the agent'), { cause: error })
        }
      }
      throw new Error('Could not find a free name for the agent.')
    },
    createChannel: async (body: WatchChannelCreate): Promise<WatchChannel> => {
      try {
        return await unwrap(api.POST('/api/me/artifact-watch-channels', { body }))
      } catch (error) {
        throw new Error(watchErrorText(error, 'Could not set it up'), { cause: error })
      }
    },
    watch: async (artifactId: string, channel: string, events: WatchEvent[]) => {
      try {
        return await unwrap(
          api.POST('/api/artifacts/{artifact_id}/watches', {
            ...artifactPath(artifactId),
            body: { channel, events },
          }),
        )
      } catch (error) {
        throw new Error(watchErrorText(error, 'Could not watch this artifact'), {
          cause: error,
        })
      }
    },
    makeDefault: async (channelId: string): Promise<void> => {
      await unwrap(
        api.PATCH('/api/me/artifact-watch-channels/{channel_id}', {
          ...channelPath(channelId),
          body: { is_default: true },
        }),
      )
    },
  }
}

export const QUICK_DIGEST = 15

const BECOMES_DEFAULT = 'It also becomes your default for future watches.'

export type QuickPlan =
  | { kind: 'channel'; channelId: string; summary: string }
  | { kind: 'new'; agentId: string | null; summary: string }
  | { kind: 'none'; summary: string }
  | { kind: 'watching'; summary: string }

function channelSentence(c: WatchChannel): string {
  const name = `“${c.name ?? 'your channel'}”`
  if (c.target_kind === 'url')
    return `New versions and comments are sent to ${name}${c.url ? ` at ${c.url}` : ''}.`
  const where = c.deliver_to === 'agnes' ? 'your Inbox' : surfaceLabel(c.deliver_to)
  return `New versions and comments go to ${name}, which tells you in ${where}, ${digestLabel(c.digest_minutes)}.`
}

export function quickPlan(
  channels: WatchChannel[],
  defaultId: string | null | undefined,
  agents: WatcherAgent[],
  agentsFailed: boolean,
  taken: ReadonlySet<string> = new Set(),
): QuickPlan {
  const watching = channels.find((c) => taken.has(c.id))
  if (watching)
    return {
      kind: 'watching',
      summary: `You already watch this through “${watching.name ?? 'your channel'}”. Use More options to add another channel.`,
    }
  const existing = channels.find((c) => c.id === initialChannel(channels, defaultId, taken))
  if (existing)
    return {
      kind: 'channel',
      channelId: existing.id,
      summary: `${channelSentence(existing)}${existing.id === defaultId ? '' : ` ${BECOMES_DEFAULT}`}`,
    }
  if (agentsFailed)
    return {
      kind: 'none',
      summary: 'Inbox notes aren’t available on this instance, so pick a URL under More options.',
    }
  const agent = agents.find((a) => /^Artifact watcher( \d+)?$/.test(a.name))
  return {
    kind: 'new',
    agentId: agent?.id ?? null,
    summary: `${agent ? `“${agent.name}”` : currentBrand().full} leaves you a short note in your Inbox when this changes, at most one every ${QUICK_DIGEST} minutes. ${agent ? BECOMES_DEFAULT : 'It’s set up for you and used for future notifications too.'}`,
  }
}
