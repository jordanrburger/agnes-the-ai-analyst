import { ApiError } from '../../../api/errors'
import { currentBrand } from '../../../brand'
import type { SettingsChange, SettingItem, SettingValue } from '../../../patterns/settingsParts'
import type { OverviewResponse, SettingsResponse } from '../api'
import { AI_SETTINGS_REDESIGN } from '../model'
import { text, valueOf } from '../connections/shared'

export type ProviderRow = NonNullable<OverviewResponse['ai_providers']>[number]
export type ProviderUse = ProviderRow['uses'][number]
export type ChatMain = NonNullable<OverviewResponse['ai_chat_main']>
export type ChatTarget = 'main' | 'own'

export const CHAT_PROVIDER = 'chat.llm.provider'
export const CHAT_GATEWAY_PROVIDER = 'chat.llm.gateway.provider'

export const ROUTING_SWITCH = 'features.llm_model_routing_enabled'
export const RUNTIME_SWITCH = 'features.inprocess_llm_runtime_enabled'

export const KINDS = ['anthropic', 'vertex', 'openai_compat', 'openai', 'google'] as const
export type Kind = (typeof KINDS)[number]

const RUNTIME_KINDS: readonly string[] = ['openai', 'google']
const EFFORT_KINDS: readonly string[] = ['openai_compat', 'openai', 'vertex']
export const EFFORTS = ['low', 'medium', 'high'] as const

const NAME_PATTERN = /^[a-z][a-z0-9_-]{0,31}$/

export const isOn = (data: SettingsResponse, key: string) => valueOf(data, key) === true

export const redesignOn = (data: SettingsResponse) => isOn(data, AI_SETTINGS_REDESIGN)

export const needsKey = (kind: string) => kind !== 'vertex'

export const lockOf = (items: SettingItem[], key: string): string | undefined =>
  items.find((i) => i.key === key)?.lockedReason ?? undefined

export const takesEffort = (kind: string) => EFFORT_KINDS.includes(kind)

export function kindBlocked(data: SettingsResponse, kind: string): string | undefined {
  return RUNTIME_KINDS.includes(kind) && !isOn(data, RUNTIME_SWITCH)
    ? 'Turn on “Run AI calls on any provider” under Advanced settings first.'
    : undefined
}

export function kindOptions(
  data: SettingsResponse,
): { value: Kind; label: string; about: string }[] {
  const labels = data.settings.find((s) => s.key === 'ai.provider')?.option_labels ?? {}
  return KINDS.map((value) => {
    const [label, about] = labels[value] ?? []
    return { value, label: label || value, about: about || '' }
  })
}

export function kindLabel(data: SettingsResponse, kind: string): string {
  return kindOptions(data).find((o) => o.value === kind)?.label ?? kind
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

export function providerBlocks(data: SettingsResponse): Record<string, Record<string, unknown>> {
  const section = valueOf(data, 'ai.providers')
  if (!isRecord(section)) return {}
  return Object.fromEntries(
    Object.entries(section).filter((entry): entry is [string, Record<string, unknown>] =>
      isRecord(entry[1]),
    ),
  )
}

export interface ProviderForm {
  name: string
  kind: string
  address: string
  project: string
  region: string
  models: string[]
  effort: string
  key: string
  anthropicOn: boolean
  anthropicAddress: string
}

export function mainForm(data: SettingsResponse): ProviderForm {
  return {
    name: '',
    kind: text(valueOf(data, 'ai.provider')) || 'anthropic',
    address: text(valueOf(data, 'ai.base_url')),
    project: text(valueOf(data, 'ai.vertex.project_id')),
    region: text(valueOf(data, 'ai.vertex.region')),
    models: [],
    effort: '',
    key: '',
    anthropicOn: false,
    anthropicAddress: '',
  }
}

export function namedForm(data: SettingsResponse, name: string | null): ProviderForm {
  const block = (name && providerBlocks(data)[name]) || {}
  const vertex = isRecord(block.vertex) ? block.vertex : {}
  return {
    name: name ?? '',
    kind: text(block.provider).toLowerCase(),
    address: text(block.base_url),
    project: text(vertex.project_id),
    region: text(vertex.region),
    models: Array.isArray(block.models) ? block.models.map(text).filter(Boolean) : [],
    effort: text(block.reasoning_effort),
    key: '',
    anthropicOn: !!text(block.anthropic_base_url),
    anthropicAddress: text(block.anthropic_base_url),
  }
}

export interface FormProblems {
  name?: string
  kind?: string
  address?: string
  anthropicAddress?: string
  project?: string
  region?: string
  models?: string
  key?: string
}

function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch {
    return false
  }
}

export function problemsOf(
  form: ProviderForm,
  data: SettingsResponse,
  mode: { main: boolean; adding: boolean },
): FormProblems {
  const problems: FormProblems = {}
  if (mode.adding) {
    if (!form.name) problems.name = 'Give the provider a name.'
    else if (!NAME_PATTERN.test(form.name))
      problems.name =
        'Use up to 32 lowercase letters, digits, dashes and underscores, starting with a letter.'
    else if (form.name in providerBlocks(data)) problems.name = 'A provider already has this name.'
  }
  if (!form.kind) problems.kind = 'Pick what kind of provider this is.'
  if (form.kind === 'openai_compat' && !isHttpUrl(form.address))
    problems.address = 'Enter the full address, starting with https://.'
  if (form.kind === 'openai_compat' && form.anthropicOn && !isHttpUrl(form.anthropicAddress.trim()))
    problems.anthropicAddress = 'Enter the full address, starting with https://.'
  if (form.kind === 'vertex' && !form.project) problems.project = 'Enter the Google Cloud project.'
  if (!mode.main && form.kind !== 'openai_compat' && form.models.length === 0)
    problems.models = 'Add at least one model.'
  if (form.kind === 'anthropic' && form.key.trim() && !form.key.trim().startsWith('sk-ant-'))
    problems.key = 'That isn’t an Anthropic key. Anthropic keys start with sk-ant-.'
  return problems
}

function itemChange(
  items: SettingItem[],
  key: string,
  before: string,
  after: string,
): SettingsChange[] {
  const item = items.find((i) => i.key === key)
  if (!item || before === after) return []
  return [{ item, before: item.value, after, reset: false }]
}

export function mainChanges(
  items: SettingItem[],
  start: ProviderForm,
  form: ProviderForm,
): SettingsChange[] {
  const compat = form.kind === 'openai_compat'
  const vertex = form.kind === 'vertex'
  return [
    ...itemChange(items, 'ai.provider', start.kind, form.kind),
    ...(compat ? itemChange(items, 'ai.base_url', start.address, form.address.trim()) : []),
    ...(vertex
      ? [
          ...itemChange(items, 'ai.vertex.project_id', start.project, form.project.trim()),
          ...itemChange(items, 'ai.vertex.region', start.region, form.region.trim()),
        ]
      : []),
  ]
}

export function sameSettings(a: ProviderForm, b: ProviderForm): boolean {
  return sameForm({ ...a, key: '' }, { ...b, key: '' })
}

const COMPAT_ONLY = ['base_url', 'anthropic_base_url', 'structured_output', 'verify_ssl']

export function providerBlock(
  existing: Record<string, unknown> | undefined,
  form: ProviderForm,
): Record<string, unknown> {
  const block: Record<string, unknown> = { ...existing }
  if (form.kind !== 'openai_compat') for (const key of COMPAT_ONLY) delete block[key]
  if (form.kind !== 'vertex') delete block.vertex
  delete block.reasoning_effort
  block.provider = form.kind
  block.models = form.models
  if (form.kind === 'openai_compat') {
    block.base_url = form.address.trim()
    if (form.anthropicOn) block.anthropic_base_url = form.anthropicAddress.trim()
    else delete block.anthropic_base_url
  }
  if (form.kind === 'vertex') {
    const vertex: Record<string, unknown> = { project_id: form.project.trim() }
    if (form.region.trim()) vertex.region = form.region.trim()
    block.vertex = vertex
  }
  if (takesEffort(form.kind) && form.effort) block.reasoning_effort = form.effort
  return block
}

export function providersChange(
  items: SettingItem[],
  next: Record<string, Record<string, unknown>>,
): SettingsChange[] {
  const item = items.find((i) => i.key === 'ai.providers')
  if (!item) return []
  return [{ item, before: item.value, after: next as SettingValue, reset: false }]
}

export function withProvider(
  data: SettingsResponse,
  form: ProviderForm,
): Record<string, Record<string, unknown>> {
  const blocks = providerBlocks(data)
  return { ...blocks, [form.name]: providerBlock(blocks[form.name], form) }
}

export function withoutProvider(
  data: SettingsResponse,
  name: string,
): Record<string, Record<string, unknown>> {
  return Object.fromEntries(
    Object.entries(providerBlocks(data)).filter(([other]) => other !== name),
  )
}

export function sameForm(a: ProviderForm, b: ProviderForm): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

export interface Refusal {
  field?: keyof FormProblems
  text: string
}

const MODEL_REFUSALS: Record<string, string> = {
  ai_provider_model_still_pinned:
    'An agent still uses one of these models. Change that agent’s model first, then try again.',
  ai_provider_model_still_default:
    'A setting under Chat models still uses one of these models. Change it first, then try again.',
  ai_provider_model_still_routed:
    'A model route still sends calls to one of these models. Change or remove that route first, then try again.',
  ai_provider_claude_only_workload:
    'A model route for a task that only runs on Claude names one of these models. Change that route first.',
  ai_provider_model_duplicate:
    'Another provider already serves one of these models. Each model can come from one provider only.',
}

const REFUSALS: Record<string, string> = {
  ai_provider_runtime_off: '“Run AI calls on any provider” is off, so this kind can’t be saved.',
  llm_model_routing_disabled: '“Route AI calls by task” is off, so providers can’t be changed.',
  search_provider_invalid:
    'Search still uses this provider. Pick another one for search or clear it under Integrations, then try again.',
  vault_key_not_configured:
    'This server can’t store keys yet. Ask whoever runs the server to set up its key storage (AGNES_VAULT_KEY).',
  vault_key_invalid:
    'This server can’t store keys yet. Ask whoever runs the server to check its key storage (AGNES_VAULT_KEY).',
}

export function refusalOf(err: unknown, fallback: string): Refusal {
  const api = err instanceof ApiError ? err : err instanceof Error ? err.cause : undefined
  if (!(api instanceof ApiError)) return { text: fallback }
  const detail = isRecord(api.detail) ? api.detail : {}
  const code = text(detail.error) || text(detail.code)
  const field = text(detail.field)
  if (code === 'llm_base_url_host_not_allowed')
    return {
      field: field.endsWith('.anthropic_base_url') ? 'anthropicAddress' : 'address',
      text: 'The server doesn’t allow this address yet. Ask whoever runs the server to allow its host (AGNES_LLM_BASE_URL_HOST_ALLOWLIST).',
    }
  if (code === 'chat_llm_gateway_provider_invalid')
    return {
      text: 'Chat’s Claude calls still go to this provider through its Anthropic address. Send them somewhere else first, then try again.',
    }
  if (code === 'ai_provider_bad_name')
    return {
      field: 'name',
      text: 'Choose another name: use lowercase letters, digits, dashes and underscores, and avoid words like key, token or secret.',
    }
  if (MODEL_REFUSALS[code]) return { field: 'models', text: MODEL_REFUSALS[code] }
  if (code.startsWith('chat_main_provider_') && text(detail.message))
    return { text: text(detail.message) }
  if (REFUSALS[code]) return { text: REFUSALS[code] }
  if (code === 'ai_provider_incomplete' || code === 'ai_provider_invalid') {
    if (field.endsWith('.anthropic_base_url'))
      return { field: 'anthropicAddress', text: 'Enter the full address, starting with https://.' }
    if (field.endsWith('.base_url'))
      return { field: 'address', text: 'Enter the full address, starting with https://.' }
    if (field.endsWith('.project_id'))
      return { field: 'project', text: 'Enter a valid project ID.' }
    if (field.endsWith('.region'))
      return {
        field: 'region',
        text: 'That region isn’t valid. Use one like global, eu, us or europe-west1.',
      }
    if (field.endsWith('.models')) return { field: 'models', text: 'Add at least one model.' }
  }
  return { text: fallback }
}

export function formatsText(formats: readonly string[]): string {
  if (!formats.length) return ''
  const names = formats.map((f) => (f === 'anthropic' ? 'Anthropic' : 'OpenAI'))
  return names.length > 1
    ? `, speaks the ${names.join(' and ')} formats`
    : `, speaks the ${names[0]} format`
}

export function usesText(uses: ProviderUse[], limit = 3): string {
  if (!uses.length) return 'Nothing uses it yet.'
  const shown = uses.slice(0, limit).map((u) => u.label)
  const more = uses.length - shown.length
  return `Used by ${shown.join(', ')}${more > 0 ? ` and ${more} more` : ''}.`
}

export function chatSwitchText(
  to: ChatTarget,
  chatMain: ChatMain | null,
  rows: ProviderRow[] | null,
): string {
  const when = 'This applies from chat’s next message.'
  const brand = currentBrand().full
  if (to === 'own')
    return chatMain?.own_key_stored
      ? `Chat’s Claude calls will go to Anthropic with the chat key. ${brand}’s own AI calls stay on the main provider. ${when}`
      : `Chat’s Claude calls will go to Anthropic with the chat key, but no chat key is stored, so ${brand} won’t save this until you add one on the Chat key card. ${when}`
  const main = rows?.find((r) => r.role === 'main')
  const chat =
    rows?.find((r) => r.role === 'chat') ??
    rows?.find((r) => r.role === 'named' && r.uses.some((u) => u.kind === 'chat'))
  const label = chatMain?.main_label ?? main?.kind_label ?? 'the main provider'
  const how = main?.kind === 'vertex' ? 'in its Google Cloud project' : 'with its key'
  const stored = chat?.key === 'stored'
  let own = ''
  if (chat?.kind === 'anthropic')
    own = stored ? ' The chat key stays stored but is no longer used.' : ''
  else if (chat)
    own = ` Chat stops using ${chat.name ?? chat.kind_label}.${stored ? ' Its key stays stored but is no longer used.' : ''}`
  return `Chat’s Claude calls will go to the main provider (${label}), ${how}.${own} ${when}`
}

export function speaksAnthropic(row: ProviderRow): boolean {
  return row.role === 'named' && row.formats.includes('anthropic')
}

export function usedByChat(row: ProviderRow): boolean {
  return row.uses.some((use) => use.kind === 'chat')
}

export function chatGatewayText(name: string, rows: ProviderRow[] | null): string {
  const current = rows?.find((r) => r.role === 'chat')
  if (current?.kind === 'gateway')
    return `Chat’s Claude calls will go to ${name} in the Anthropic format, with ${name}’s own key. The gateway address and key you set for chat are no longer used. This applies from chat’s next message.`
  const left = current ? ` Chat stops using ${current.kind_label}.` : ''
  return `Chat’s Claude calls will go to ${name} in the Anthropic format, with ${name}’s own key. ${currentBrand().full}’s own AI calls and the other providers stay as they are.${left} This applies from chat’s next message.`
}
