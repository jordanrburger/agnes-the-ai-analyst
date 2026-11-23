import { sectionHash } from './arrival'

export type FrameMessage = Record<string, unknown> & { type: string }

export const OPAQUE_ORIGIN = 'null'

export function frameMessage(
  event: MessageEvent,
  frame: HTMLIFrameElement | null | undefined,
): FrameMessage | null {
  const win = frame?.contentWindow
  if (!win || event.source !== win || event.origin !== OPAQUE_ORIGIN) return null
  const data = event.data as unknown
  if (!data || typeof data !== 'object') return null
  const type = (data as { type?: unknown }).type
  return typeof type === 'string' ? (data as FrameMessage) : null
}

export function postToFrame(
  frame: HTMLIFrameElement | null | undefined,
  message: Record<string, unknown>,
): boolean {
  const win = frame?.contentWindow
  if (!win) return false
  try {
    win.postMessage(message, '*')
    return true
  } catch {
    return false
  }
}

const ID_RE = /^[A-Za-z0-9_-]{1,128}$/
export const SECTION_RE = /^[A-Za-z][A-Za-z0-9_-]{0,127}$/
const ANCHOR_RE =
  /^(?:rv-thread-[A-Za-z0-9_-]{1,128}|present(?:=[1-9][0-9]{0,4})?|[A-Za-z][A-Za-z0-9_-]{0,127})$/

function versionOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value < 1_000_000
    ? value
    : null
}

export interface NavigateRequest {
  share: string
  page: string | null
  pageVersion: number | null
  version: number | null
  anchor: string | null
}

export function navigateRequest(msg: FrameMessage): NavigateRequest | null {
  if (msg.type !== 'pub-navigate') return null
  const share = typeof msg.share === 'string' && ID_RE.test(msg.share) ? msg.share : null
  if (!share) return null
  let page: string | null = null
  if (msg.page !== undefined) {
    if (typeof msg.page !== 'string' || !ID_RE.test(msg.page)) return null
    page = msg.page
  }
  const pageVersion = page && msg.page_version !== undefined ? versionOf(msg.page_version) : null
  if (page && msg.page_version !== undefined && pageVersion === null) return null
  const version = !page && msg.version !== undefined ? versionOf(msg.version) : null
  if (!page && msg.version !== undefined && version === null) return null
  let anchor: string | null = null
  if (msg.anchor !== undefined) {
    if (typeof msg.anchor !== 'string' || !ANCHOR_RE.test(msg.anchor)) return null
    anchor = msg.anchor
  }
  return { share, page, pageVersion, version, anchor }
}

const MAX_OPEN_PATH = 2048

function hasControl(text: string): boolean {
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i)
    if (code < 32 || code === 127) return true
  }
  return false
}

export function openRequest(msg: FrameMessage, origin: string): string | null {
  if (msg.type !== 'pub-app-link' || typeof msg.path !== 'string') return null
  const path = msg.path
  if (path.length === 0 || path.length > MAX_OPEN_PATH) return null
  if (path[0] !== '/' || path[1] === '/' || path[1] === '\\') return null
  if (hasControl(path)) return null
  let url: URL
  try {
    url = new URL(path, origin)
  } catch {
    return null
  }
  return url.origin === origin ? url.href : null
}

export type SamePageLink =
  | { kind: 'section'; anchor: string }
  | { kind: 'shell'; hash: string }
  | { kind: 'clear' }
  | { kind: 'none' }

export function samePageLink(
  currentHash: string,
  targetHash: string,
  shellOwned: (key: string) => boolean,
): SamePageLink {
  const target = targetHash.replace(/^#/, '')
  if (target) {
    if (shellOwned(decodedHash(target))) return { kind: 'shell', hash: targetHash }
    const section = sectionHash(targetHash)
    return section ? { kind: 'section', anchor: section.slice(1) } : { kind: 'none' }
  }
  const current = currentHash.replace(/^#/, '')
  return current && !shellOwned(decodedHash(current)) && sectionHash(currentHash)
    ? { kind: 'clear' }
    : { kind: 'none' }
}

function decodedHash(raw: string): string {
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

export function spaceTrailFor(
  trail: readonly string[],
  current: { shareId: string | null | undefined; isSpace: boolean },
  target: string,
): string[] {
  const path = current.isSpace && current.shareId ? [...trail, current.shareId] : [...trail]
  const at = path.indexOf(target)
  return at >= 0 ? path.slice(0, at) : path.slice(-8)
}

export function openHref(request: NavigateRequest, trail: readonly string[]): string {
  const params = new URLSearchParams({ share: request.share })
  if (request.page) {
    params.set('page', request.page)
    if (request.pageVersion) params.set('page_version', String(request.pageVersion))
  } else if (request.version) params.set('version', String(request.version))
  if (request.anchor?.startsWith('rv-thread-')) params.set('comments', '1')
  if (trail.length) {
    params.set('space', trail.at(-1)!)
    params.set('space_path', trail.join(','))
  }
  return `/artifacts/open?${params.toString()}${request.anchor ? `#${request.anchor}` : ''}`
}

export function userActivation(): 'active' | 'inactive' | 'unknown' {
  const activation = (navigator as Navigator & { userActivation?: { isActive?: boolean } })
    .userActivation
  if (!activation || typeof activation.isActive !== 'boolean') return 'unknown'
  return activation.isActive ? 'active' : 'inactive'
}

export const PRESENT_KEYS = [
  'ArrowRight',
  'ArrowLeft',
  ' ',
  'PageDown',
  'PageUp',
  'Home',
  'End',
] as const

export function requestId(): string {
  const bytes = new Uint8Array(9)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

export function slideOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 10000
    ? value
    : null
}

export class Budget {
  private stamps: number[] = []
  constructor(
    private readonly limit: number,
    private readonly windowMs: number,
    private readonly now: () => number = Date.now,
  ) {}

  take(): boolean {
    const now = this.now()
    this.stamps = this.stamps.filter((t) => now - t < this.windowMs)
    if (this.stamps.length >= this.limit) return false
    this.stamps.push(now)
    return true
  }

  nextAt(): number {
    const now = this.now()
    this.stamps = this.stamps.filter((t) => now - t < this.windowMs)
    return this.stamps.length < this.limit ? now : this.stamps[0]! + this.windowMs
  }
}

const LANG_CODE = /^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$/

export function translatedOf(
  value: unknown,
  anchored: ReadonlySet<string>,
): Readonly<Record<string, string>> {
  const out: Record<string, string> = {}
  if (!value || typeof value !== 'object') return out
  for (const [tid, lang] of Object.entries(value as Record<string, unknown>)) {
    if (anchored.has(tid) && typeof lang === 'string' && LANG_CODE.test(lang)) out[tid] = lang
  }
  return out
}

export function languageName(code: string): string {
  try {
    return new Intl.DisplayNames(['en'], { type: 'language' }).of(code) ?? code
  } catch {
    return code
  }
}
