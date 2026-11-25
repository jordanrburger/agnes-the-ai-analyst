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

export type FrameScheme = 'light' | 'dark'

export function currentScheme(root: HTMLElement, prefersDark: boolean): FrameScheme {
  const set = root.dataset.theme
  if (set === 'dark' || set === 'light') return set
  return prefersDark ? 'dark' : 'light'
}

export function isReadyFromFrame(data: unknown): boolean {
  return (
    typeof data === 'object' &&
    data !== null &&
    (data as { type?: unknown }).type === FRAME_READY_TYPE
  )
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
