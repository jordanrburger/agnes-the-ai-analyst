import type { components } from '../../api/schema'
import { parseToolsHealth, type ToolsHealth } from './ingredients'
import { builderRetired } from '../agents-list/model'

export type PageContext = components['schemas']['AgentBuilderPageContext']
export type KnowledgeSource = components['schemas']['KnowledgeSource']
export type TemplatePrefill = components['schemas']['TemplatePrefill']
export type IndexRow = components['schemas']['AgentIndexRow']

export const TONES = ['concise', 'friendly', 'formal', 'playful'] as const
export type Tone = (typeof TONES)[number]
export const TONE_LABEL: Record<Tone, string> = {
  concise: 'Concise',
  friendly: 'Friendly',
  formal: 'Formal',
  playful: 'Playful',
}

export const STOCK_GREETING = 'Hi! How can I help?'
export const NAME_MAX = 40
export const ROLE_MAX = 90

export type AgentStatusWord = 'draft' | 'ready'

export interface Surfaces {
  [surface: string]: boolean
}

export interface WorkingCopy {
  name: string
  role: string
  instructions: string
  tone: string
  greeting: string
  knowledge: string[]
  plugins: string[]
  connections: string[]
  surfaces: Surfaces
  status: AgentStatusWord
  sign_in_modes: Record<string, string>
}

export interface BuilderAgent extends WorkingCopy {
  id: string
  slug: string | null
  is_default: boolean
  mine: boolean
  manageable: boolean
  prompt_binding: { git_path: string } | null
  voice_enabled: boolean
  tools_health: ToolsHealth
}

export const NEW_AGENT_ID = 'new-agent'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []

const flags = (value: unknown): Surfaces => {
  if (!isRecord(value)) return { web: true }
  const out: Surfaces = {}
  for (const [key, flag] of Object.entries(value)) out[key] = flag === true
  return out
}

const modes = (value: unknown): Record<string, string> => {
  if (!isRecord(value)) return {}
  const out: Record<string, string> = {}
  for (const [key, mode] of Object.entries(value)) if (typeof mode === 'string') out[key] = mode
  return out
}

const editAllowed = (card: unknown): boolean =>
  isRecord(card) &&
  isRecord(card.management) &&
  isRecord(card.management.edit) &&
  card.management.edit.available === true

const binding = (value: unknown): BuilderAgent['prompt_binding'] =>
  isRecord(value) && typeof value.git_path === 'string' ? { git_path: value.git_path } : null

export function parseAgent(raw: unknown): BuilderAgent {
  const row = isRecord(raw) ? raw : {}
  return {
    id: text(row.id),
    slug: text(row.slug) || null,
    is_default: row.is_default === true,
    mine: row.mine !== false,
    manageable: row.mine !== false || editAllowed(row.card),
    prompt_binding: binding(row.prompt_binding),
    voice_enabled: row.voice_enabled === true,
    tools_health: parseToolsHealth(row),
    name: text(row.name),
    role: text(row.role),
    instructions: text(row.instructions),
    tone: text(row.tone) || 'concise',
    greeting: text(row.greeting),
    knowledge: strings(row.knowledge),
    plugins: strings(row.plugins),
    connections: strings(row.connections),
    surfaces: flags(row.surfaces),
    status: row.status === 'ready' ? 'ready' : 'draft',
    sign_in_modes: modes(row.sign_in_modes),
  }
}

export function newAgent(prefill?: TemplatePrefill['fields'] | null): BuilderAgent {
  return {
    id: NEW_AGENT_ID,
    slug: null,
    is_default: false,
    mine: true,
    manageable: true,
    prompt_binding: null,
    voice_enabled: false,
    tools_health: parseToolsHealth(null),
    name: prefill?.name ?? '',
    role: prefill?.role ?? '',
    instructions: prefill?.instructions ?? '',
    tone: prefill?.tone ?? 'concise',
    greeting: prefill?.greeting ?? STOCK_GREETING,
    knowledge: prefill?.knowledge ?? [],
    plugins: [],
    connections: [],
    surfaces: {
      web: true,
      slack: false,
      telegram: false,
      cli: false,
      mcp: false,
    },
    status: 'draft',
    sign_in_modes: {},
  }
}

export function workingCopy(agent: WorkingCopy): WorkingCopy {
  return {
    name: agent.name,
    role: agent.role,
    instructions: agent.instructions,
    tone: agent.tone,
    greeting: agent.greeting,
    knowledge: agent.knowledge,
    plugins: agent.plugins,
    connections: agent.connections,
    surfaces: agent.surfaces,
    status: agent.status,
    sign_in_modes: agent.sign_in_modes,
  }
}

export const snapshot = (agent: WorkingCopy): string => JSON.stringify(workingCopy(agent))

export interface AgentPayload extends Omit<WorkingCopy, 'name' | 'instructions'> {
  name?: string
  instructions?: string
}

export function agentPayload(
  agent: BuilderAgent,
  { creating }: { creating: boolean },
): AgentPayload {
  const { name, instructions, ...rest } = workingCopy(agent)
  const named = name.trim() ? { name } : creating ? { name: 'Untitled' } : {}
  return {
    ...rest,
    ...named,
    ...(agent.prompt_binding ? {} : { instructions }),
  }
}

export function readyBlocker(
  agent: Pick<WorkingCopy, 'name' | 'role' | 'instructions'>,
): string | null {
  const named = agent.name.trim() !== ''
  const said = agent.role.trim() !== '' || agent.instructions.trim() !== ''
  if (!named && !said) return 'Give it a name and say what it does to mark it ready.'
  if (!named) return 'Give it a name to mark it ready.'
  if (!said) return 'Say what it does, in the role or the instructions, to mark it ready.'
  return null
}

export interface RefusedItem {
  type: string
  id: string
}

export function saveErrorText(
  detail: unknown,
  status: number,
  nameOf: (item: RefusedItem) => string,
): string {
  if (isRecord(detail)) {
    if (detail.code === 'scope_item_not_accessible') {
      const name = nameOf({
        type: text(detail.item_type),
        id: text(detail.item_id),
      })
      if (name)
        return `You don’t have access to ${name} yourself, so you can’t add it to this agent. Ask an admin to give you access, or to add it for you.`
    }
    if (text(detail.message).trim()) return text(detail.message).trim()
  }
  if (text(detail).trim()) return text(detail).trim()
  return `HTTP ${status}`
}

export function isShared(row: Pick<IndexRow, 'sharing'> | undefined): boolean {
  const sharing = row?.sharing
  return !!sharing && (sharing.groups.length > 0 || sharing.visibility === 'workspace')
}

export function isSharedOrWaiting(row: Pick<IndexRow, 'sharing'> | undefined): boolean {
  return isShared(row) || (row?.sharing?.pending.length ?? 0) > 0
}

export const savedToastText = (row: Pick<IndexRow, 'sharing'> | undefined): string =>
  isShared(row)
    ? "Agent saved. Everyone it's shared with sees the change right away."
    : 'Agent saved.'

const groupWords = (groups: string[]): string =>
  groups.length === 1 ? (groups[0] ?? '') : `${groups.length} groups`

export function sharingSummary(row: Pick<IndexRow, 'sharing'> | undefined): string[] {
  const sharing = row?.sharing
  if (!sharing) return []
  const out: string[] = []
  if (sharing.visibility === 'workspace') out.push('Shared with everyone')
  else if (sharing.groups.length) out.push(`Shared with ${groupWords(sharing.groups)}`)
  if (sharing.pending.length) out.push(`${groupWords(sharing.pending)} waiting for approval`)
  if (sharing.rejected.length) out.push(`${groupWords(sharing.rejected)} declined`)
  return out
}

export function sharingTip(row: Pick<IndexRow, 'sharing'> | undefined): string {
  const sharing = row?.sharing
  const parts = [isShared(row) ? `${sharingSummary(row)[0]}.` : 'Only you can use it.']
  if (sharing?.pending.length) parts.push(`Waiting for approval: ${sharing.pending.join(', ')}.`)
  if (sharing?.rejected.length)
    parts.push(`Declined: ${sharing.rejected.join(', ')}. Open Share to see why.`)
  return parts.join(' ')
}

export type ShareChipTone = 'shared' | 'declined' | 'waiting' | 'none'

export interface ShareChip {
  label: string
  tone: ShareChipTone
}

export function sharingChips(row: Pick<IndexRow, 'sharing'> | undefined): ShareChip[] {
  const sharing = row?.sharing
  if (!sharing) return [{ label: 'Not shared', tone: 'none' }]
  const out: ShareChip[] = []
  if (sharing.visibility === 'workspace') out.push({ label: 'Everyone', tone: 'shared' })
  else if (sharing.groups.length) out.push({ label: groupWords(sharing.groups), tone: 'shared' })
  if (sharing.rejected.length)
    out.push({ label: `${groupWords(sharing.rejected)}: declined by an admin`, tone: 'declined' })
  if (sharing.pending.length)
    out.push({ label: `${groupWords(sharing.pending)}: waiting for approval`, tone: 'waiting' })
  return out.length ? out : [{ label: 'Not shared', tone: 'none' }]
}

export const sharingChip = (row: Pick<IndexRow, 'sharing'> | undefined): string =>
  sharingChips(row)
    .map((chip) => chip.label)
    .join(', ')

export function addressHint(status: AgentStatusWord): string {
  if (builderRetired())
    return 'Taken from its first name. Renaming keeps it, so scripts keep working.'
  return status === 'ready'
    ? 'Set when you marked it ready.'
    : 'Follows the name until you mark it ready.'
}

export const displayName = (agent: Pick<WorkingCopy, 'name'>, fallback: string): string =>
  agent.name.trim() || fallback
