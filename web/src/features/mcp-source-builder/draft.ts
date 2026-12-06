import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import { DISPLAY_NAME_MAX, mcpDisplayNamesOn } from '../mcp-sources/displayName'

export type McpDraft = components['schemas']['McpDraft']
export type McpPatch = components['schemas']['McpPatch']
export type McpTurnResponse = components['schemas']['McpTurnResponse']
export type PreviewIntrospectRequest = components['schemas']['PreviewIntrospectRequest']

export interface BuilderTool {
  name: string
  description: string | null
  inputSchema: Record<string, unknown> | null
  readOnly: boolean | null
  enabled: boolean
}

export const TRANSPORTS = [
  { value: 'http', label: 'HTTP' },
  { value: 'sse', label: 'SSE' },
  { value: 'stdio', label: 'stdio' },
]

export const AUTH_METHODS = [
  { value: 'none', label: 'None' },
  { value: 'bearer', label: 'Bearer token' },
  { value: 'oauth', label: 'OAuth' },
]

export const EMPTY_DRAFT: McpDraft = {
  name: '',
  transport: 'http',
  url: '',
  command: '',
  args: [],
  auth_method: '',
  auth_secret_env: '',
  scope: 'shared',
  auth_decided: false,
  introspected: false,
  tool_names: [],
}

const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

export function isValidName(name: string): boolean {
  return NAME_RE.test(name.trim())
}

export function toIdentifier(text: string): string {
  let out = text
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (/^[0-9]/.test(out)) out = `mcp_${out}`
  return out.slice(0, 64)
}

export function hostIdentifier(url: string): string {
  try {
    return toIdentifier(new URL(url).hostname)
  } catch {
    return ''
  }
}

function hostName(url: string): string {
  try {
    return new URL(url).hostname
  } catch {
    return ''
  }
}

export function filledName(name: string, url: string): string {
  if (mcpDisplayNamesOn()) return name.trim() ? name : hostName(url) || name
  return isValidName(name) ? name : hostIdentifier(url) || name
}

export function signsInPerUser(draft: McpDraft): boolean {
  return draft.auth_method === 'oauth'
}

export function sourceScope(draft: McpDraft): string {
  return signsInPerUser(draft) ? 'per_user' : draft.scope
}

export function connectionPayload(draft: McpDraft) {
  const payload: {
    transport: string
    url?: string
    command?: string
    args?: string[]
    auth_method?: string
    auth_secret_env?: string
  } = { transport: draft.transport }
  if (draft.transport === 'stdio') {
    payload.command = draft.command.trim()
    payload.args = (draft.args ?? []).filter((arg) => arg.trim())
  } else {
    payload.url = draft.url.trim()
  }
  if (draft.auth_method && draft.auth_method !== 'none') payload.auth_method = draft.auth_method
  if (draft.auth_secret_env.trim()) payload.auth_secret_env = draft.auth_secret_env.trim()
  return payload
}

export function connectionKey(draft: McpDraft): string {
  return JSON.stringify(connectionPayload(draft))
}

function hasEndpoint(draft: McpDraft): boolean {
  return draft.transport === 'stdio' ? !!draft.command.trim() : !!draft.url.trim()
}

export function canCheck(draft: McpDraft): boolean {
  return hasEndpoint(draft)
}

function nameBlocker(name: string): string | null {
  if (mcpDisplayNamesOn()) {
    if (!name) return 'Add a name first.'
    return name.length > DISPLAY_NAME_MAX
      ? `Keep the name to ${DISPLAY_NAME_MAX} characters.`
      : null
  }
  if (!name) return 'Add a name first — letters, digits and underscores.'
  if (!isValidName(name)) {
    return `The name becomes a database identifier: letters, digits and underscores only, starting with a letter. Try "${toIdentifier(name) || 'acme_crm'}".`
  }
  return null
}

export function saveBlocker(draft: McpDraft): string | null {
  const blocked = nameBlocker(draft.name.trim())
  if (blocked) return blocked
  if (signsInPerUser(draft)) {
    if (draft.transport === 'stdio') {
      return 'OAuth sign-in needs an HTTP or SSE endpoint — a stdio server cannot redirect a browser.'
    }
    return draft.url.trim() ? null : 'Add the endpoint URL first.'
  }
  if (!hasEndpoint(draft)) {
    return draft.transport === 'stdio'
      ? 'Add the command to run first.'
      : 'Add the endpoint URL first.'
  }
  if (!draft.introspected) {
    return `Check the connection first — until ${currentBrand().full} has read the tool list there is nothing to register.`
  }
  return null
}

export function isDirty(draft: McpDraft): boolean {
  return JSON.stringify(draft) !== JSON.stringify(EMPTY_DRAFT)
}

const TEXT_KEYS = ['name', 'url', 'command', 'auth_secret_env', 'scope', 'transport'] as const

export function applyPatch(draft: McpDraft, patch: McpPatch, sent: McpDraft): McpDraft {
  const next = { ...draft }
  for (const key of TEXT_KEYS) {
    const value = patch[key]
    if (value != null && draft[key] === sent[key]) next[key] = value
  }
  if (patch.args != null && JSON.stringify(draft.args) === JSON.stringify(sent.args)) {
    next.args = patch.args
  }
  if (patch.auth_method != null && draft.auth_method === sent.auth_method) {
    next.auth_method = patch.auth_method
    next.auth_decided = true
  }
  if (connectionKey(next) !== connectionKey(draft)) next.introspected = false
  return next
}
