export const ROOT_TAB = '_root'
export const MAX_PINNABLE_TABS = 8
export const RENEW_AFTER_MS = 20 * 60 * 1000
export const RENEW_RETRY_MS = 60 * 1000

export interface DeclaredTab {
  id: string
  label: string
  path: string
}

function safeRelative(path: string | null | undefined): string | null {
  const rel = (path ?? '').trim().replace(/^\/+/, '')
  if (!rel) return ''
  if (/^[a-z][a-z0-9+.-]*:/i.test(rel) || rel.includes('\\')) return null
  if (/%(2e|2f|5c)/i.test(rel)) return null
  const route = rel.split(/[?#]/, 1)[0] ?? ''
  let decoded: string
  try {
    decoded = decodeURIComponent(route)
  } catch {
    return null
  }
  if (decoded.includes('\\') || decoded.includes('%')) return null
  if (decoded.split('/').some((part) => part === '..' || part === '.')) return null
  return rel
}

export function isIsolatedOrigin(url: string): boolean {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:'
  } catch {
    return false
  }
}

export const FRAME_ASK_TYPE = 'agnes:ask'
export const MAX_FRAME_ASK_CHARS = 4000
export const FRAME_ASK_MIN_GAP_MS = 5000
export const FRAME_READY_TYPE = 'agnes:ready'
export const FRAME_THEME_TYPE = 'agnes:theme'

export const FRAME_MENU_TYPE = 'agnes:menu'
export const FRAME_LOCATION_TYPE = 'agnes:location'
export const FRAME_NAVIGATE_TYPE = 'agnes:navigate'
export const FRAME_NAVIGATE_WAIT_MS = 1500
export const FRAME_ARRIVAL_WAIT_MS = 10000
export const MAX_LOCATION_TEXT = 120

export interface FrameLocation {
  tab: string | null
  title: string | null
  period: string | null
  company: string | null
  /**
   * The app's own plain address parameters for this place (a step such as `lens`), mirrored into
   * Agnes's address so reload, Back and shared links come back to it. Null when the app doesn't say,
   * which leaves Agnes's address alone.
   */
  params: Record<string, string> | null
}

/** Search keys Agnes owns on the app view; an app can never set or receive them. */
export const AGNES_SEARCH_KEYS: ReadonlySet<string> = new Set([
  'tab',
  'chat',
  'settings',
  'ops',
  'ask',
  'flag',
])
const PASS_KEY = /^[a-z][a-z0-9_]{0,31}$/
const PASS_VALUE = /^[A-Za-z0-9 ._:+-]{1,128}$/
export const PASS_MAX = 5

/**
 * The plain parameters an address carries for the app itself (such as `entity`, `period` or `lens`):
 * short, plain values only, never Agnes's own keys, at most five. Undefined when there are none.
 */
export function passParams(raw: Record<string, unknown>): Record<string, string> | undefined {
  const entries = Object.entries(raw).filter(
    ([key, value]) =>
      !AGNES_SEARCH_KEYS.has(key) &&
      PASS_KEY.test(key) &&
      typeof value === 'string' &&
      PASS_VALUE.test(value),
  ) as [string, string][]
  return entries.length ? Object.fromEntries(entries.slice(0, PASS_MAX)) : undefined
}

/** A stable text for comparing two sets of passed parameters (order doesn't matter). */
export function passKey(pass: Record<string, string> | undefined | null): string {
  if (!pass) return ''
  return new URLSearchParams(Object.entries(pass).sort(([a], [b]) => a.localeCompare(b))).toString()
}

/** Agnes's own search keys from `search`, without any parameter that belongs to the app. */
export function agnesSearch<T extends Record<string, unknown>>(search: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(search).filter(([key]) => AGNES_SEARCH_KEYS.has(key)),
  ) as Partial<T>
}

/** The tab's own path with the passed parameters added, the tab's own ones winning. */
export function withPass(path: string, pass: Record<string, string> | undefined): string {
  if (!pass) return path
  const hashAt = path.indexOf('#')
  const hash = hashAt >= 0 ? path.slice(hashAt) : ''
  const bare = hashAt >= 0 ? path.slice(0, hashAt) : path
  // The tab's own query keeps its spelling (re-encoding it would turn `2026/10` into `2026%2F10`,
  // which the frame refuses); only the new parameters are encoded and appended.
  const queryAt = bare.indexOf('?')
  const existing = new URLSearchParams(queryAt >= 0 ? bare.slice(queryAt + 1) : '')
  const extra = new URLSearchParams(Object.entries(pass).filter(([key]) => !existing.has(key)))
  const text = extra.toString()
  if (!text) return path
  const separator = queryAt < 0 ? '?' : /[?&]$/.test(bare) ? '' : '&'
  return `${bare}${separator}${text}${hash}`
}

function locationText(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const text = value.replace(/\s+/g, ' ').trim().slice(0, MAX_LOCATION_TEXT)
  return text === '' ? null : text
}

export function locationFromFrame(data: unknown): FrameLocation | null {
  if (typeof data !== 'object' || data === null) return null
  const message = data as Record<string, unknown>
  if (message.type !== FRAME_LOCATION_TYPE) return null
  const tab = typeof message.tab === 'string' && message.tab.length <= 128 ? message.tab : null
  return {
    tab: tab === '' ? null : tab,
    title: locationText(message.title),
    period: locationText(message.period),
    company: locationText(message.company),
    params:
      typeof message.params === 'object' &&
      message.params !== null &&
      !Array.isArray(message.params)
        ? (passParams(message.params as Record<string, unknown>) ?? {})
        : null,
  }
}

export function locationLabel(fallback: string, location: FrameLocation | null): string {
  const parts = [location?.title ?? fallback, location?.period, location?.company]
  return parts.filter((part): part is string => Boolean(part)).join(' · ')
}

export type FrameScheme = 'light' | 'dark'

export function currentScheme(root: HTMLElement, prefersDark: boolean): FrameScheme {
  const set = root.dataset.theme
  if (set) return set === 'dark' ? 'dark' : 'light'
  return prefersDark ? 'dark' : 'light'
}

export function isReadyFromFrame(data: unknown): boolean {
  return (
    typeof data === 'object' &&
    data !== null &&
    (data as { type?: unknown }).type === FRAME_READY_TYPE
  )
}

export function frameNavigates(data: unknown): boolean {
  return isReadyFromFrame(data) && (data as { navigate?: unknown }).navigate === true
}

export function navigateMessage(tab: string, path: string) {
  return { type: FRAME_NAVIGATE_TYPE, tab, path }
}

export function frameOrigin(url: string, pageOrigin: string): string {
  return isIsolatedOrigin(url) ? new URL(url).origin : pageOrigin
}

export function frameAskAllowed(now: number, last: number, busy: boolean): boolean {
  return !busy && now - last >= FRAME_ASK_MIN_GAP_MS
}

export function askFromFrame(data: unknown): string | null {
  if (typeof data !== 'object' || data === null) return null
  const message = data as { type?: unknown; question?: unknown }
  if (message.type !== FRAME_ASK_TYPE || typeof message.question !== 'string') return null
  const question = message.question.trim().slice(0, MAX_FRAME_ASK_CHARS)
  return question === '' ? null : question
}

export type FrameTarget = { mode: 'isolated' | 'preview'; src: string } | { mode: 'owner_only' }

export function frameTarget(
  app: { url: string; slug: string; myRole: string | undefined },
  path: string | null | undefined,
): FrameTarget {
  const rel = safeRelative(path) ?? ''
  if (isIsolatedOrigin(app.url)) {
    const origin = new URL(app.url).origin
    return { mode: 'isolated', src: `${origin}/${rel}` }
  }
  if (app.myRole !== 'owner') return { mode: 'owner_only' }
  return { mode: 'preview', src: `/apps/${encodeURIComponent(app.slug)}/${rel}` }
}

export function tabsOf(declared: DeclaredTab[] | undefined, appLabel: string) {
  if (!declared || declared.length === 0) return []
  return [
    { id: ROOT_TAB, label: appLabel, path: '' },
    ...declared.filter((tab) => tab.id !== ROOT_TAB),
  ]
}

export function pinnableTabs(
  tabs: { id: string; label: string }[],
): { id: string; label: string }[] {
  return tabs
    .filter((tab) => tab.id !== ROOT_TAB)
    .slice(0, MAX_PINNABLE_TABS)
    .map((tab) => ({ id: tab.id, label: tab.label }))
}

export const FRAME_COMMAND_TYPE = 'agnes:command'
export const FRAME_COMMAND_RESULT_TYPE = 'agnes:command-result'
export const FRAME_COMMAND_TIMEOUT_MS = 12000
export const MAX_COMMAND_MESSAGE_CHARS = 500
export const MAX_COMMAND_RESULT_CHARS = 16000

export type UiCommandKind = 'navigate' | 'open' | 'fill' | 'click'

export interface UiCommand {
  id: string
  target: string
  kind: UiCommandKind
  description: string
  destructive: boolean
  parameters: Record<string, unknown>
  agent: string
  expiresInMs: number
}

export interface UiCommandReport {
  ok: boolean
  message: string
  result?: unknown
  declined?: boolean
}

const COMMAND_KINDS: readonly string[] = ['navigate', 'open', 'fill', 'click']

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function uiCommandsFrom(data: unknown): UiCommand[] {
  const list = isRecord(data) && Array.isArray(data.commands) ? data.commands : []
  return list.flatMap((raw): UiCommand[] => {
    if (!isRecord(raw)) return []
    const { id, target, kind, description, destructive, parameters, agent, expires_in } = raw
    if (typeof id !== 'string' || id === '' || typeof target !== 'string') return []
    if (typeof kind !== 'string' || !COMMAND_KINDS.includes(kind)) return []
    return [
      {
        id,
        target,
        kind: kind as UiCommandKind,
        description: typeof description === 'string' ? description : target,
        destructive: destructive === true,
        parameters: isRecord(parameters) ? parameters : {},
        agent: typeof agent === 'string' && agent !== '' ? agent : 'An agent',
        expiresInMs: typeof expires_in === 'number' ? Math.max(0, expires_in * 1000) : 15000,
      },
    ]
  })
}

export function commandMessage(command: UiCommand) {
  return {
    type: FRAME_COMMAND_TYPE,
    id: command.id,
    target: command.target,
    kind: command.kind,
    parameters: command.parameters,
  }
}

export function commandResultFromFrame(data: unknown, id: string): UiCommandReport | null {
  if (!isRecord(data) || data.type !== FRAME_COMMAND_RESULT_TYPE) return null
  if (data.id !== id || typeof data.ok !== 'boolean') return null
  const message =
    typeof data.message === 'string' ? data.message.slice(0, MAX_COMMAND_MESSAGE_CHARS) : ''
  const report: UiCommandReport = { ok: data.ok, message }
  if (data.result !== undefined) {
    const text = JSON.stringify(data.result)
    const size = text === undefined ? 0 : new TextEncoder().encode(text).length
    if (size <= MAX_COMMAND_RESULT_CHARS) report.result = data.result
  }
  return report
}

export const DECLINED_REPORT: UiCommandReport = {
  ok: false,
  declined: true,
  message: 'The person declined the command.',
}

export const FRAME_SILENT_REPORT: UiCommandReport = {
  ok: false,
  message: 'The app did not answer the command in time.',
}

export function confirmationLine(command: UiCommand): string {
  return `${command.agent} wants to: ${command.description}`
}
