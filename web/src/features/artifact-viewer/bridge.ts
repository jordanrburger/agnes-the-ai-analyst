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

export const EDIT_OLD_MAX = 4000
export const EDIT_NEW_MAX = 4000
const EDIT_ID_RE = /^[A-Za-z0-9_-]{1,64}$/
const EDIT_CONTEXT_MAX = 200
const BEGIN_EXACT_MAX = 2000

export interface PubEdit {
  id: string
  old: string
  new: string
  prefix: string
  suffix: string
  occurrence: number
  count: number
}

export interface PubEditBegin {
  exact: string
  prefix: string
  suffix: string
  edge: 'start' | 'end'
  key?: string
  format?: 'bold' | 'italic' | 'select'
}

function countOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 10000
    ? value
    : null
}

function contextOf(value: unknown, keep: 'start' | 'end'): string {
  if (typeof value !== 'string') return ''
  return keep === 'end' ? value.slice(-EDIT_CONTEXT_MAX) : value.slice(0, EDIT_CONTEXT_MAX)
}

const editText = (value: unknown, max: number): value is string =>
  typeof value === 'string' &&
  value.length >= 1 &&
  value.length <= max &&
  value.trim() === value &&
  !hasControl(value)

export function parsePubEdit(msg: FrameMessage): PubEdit | null {
  if (msg.type !== 'pub-edit' || msg.page != null) return null
  if (typeof msg.id !== 'string' || !EDIT_ID_RE.test(msg.id)) return null
  if (!editText(msg.old, EDIT_OLD_MAX) || !editText(msg.new, EDIT_NEW_MAX)) return null
  if (msg.old === msg.new) return null
  const occurrence = countOf(msg.occurrence)
  const count = countOf(msg.count)
  if (occurrence === null || count === null || occurrence > count) return null
  return {
    id: msg.id,
    old: msg.old,
    new: msg.new,
    prefix: contextOf(msg.prefix, 'end'),
    suffix: contextOf(msg.suffix, 'start'),
    occurrence,
    count,
  }
}

export interface PubEditOpen {
  id: string
  old: string
}

export function parsePubEditOpen(
  msg: FrameMessage,
  type: 'pub-edit-open' | 'pub-undo-open' = 'pub-edit-open',
): PubEditOpen | null {
  if (msg.type !== type || msg.page != null) return null
  if (typeof msg.id !== 'string' || !EDIT_ID_RE.test(msg.id)) return null
  if (!editText(msg.old, EDIT_OLD_MAX)) return null
  return { id: msg.id, old: msg.old }
}

export function parsePubEditBegin(msg: FrameMessage): PubEditBegin | null {
  if (msg.type !== 'pub-edit-begin' || msg.page != null) return null
  const exact = msg.exact
  if (typeof exact !== 'string' || !exact.trim() || exact.length > BEGIN_EXACT_MAX) return null
  if (hasControl(exact.replace(/[\t\n]/g, ' '))) return null
  const key =
    typeof msg.key === 'string' && [...msg.key].length === 1 && !hasControl(msg.key)
      ? msg.key
      : undefined
  const format =
    msg.format === 'bold' || msg.format === 'italic' || msg.format === 'select'
      ? msg.format
      : undefined
  return {
    exact,
    prefix: contextOf(msg.prefix, 'end'),
    suffix: contextOf(msg.suffix, 'start'),
    edge: msg.edge === 'end' ? 'end' : 'start',
    ...(key ? { key } : {}),
    ...(format ? { format } : {}),
  }
}

export function parsePubUndoChange(msg: FrameMessage): PubEdit | null {
  if (msg.type !== 'pub-undo-change' || msg.page != null) return null
  if (typeof msg.id !== 'string' || !EDIT_ID_RE.test(msg.id)) return null
  if (!editText(msg.new, EDIT_OLD_MAX) || !editText(msg.old, EDIT_NEW_MAX)) return null
  if (msg.old === msg.new) return null
  const occurrence = countOf(msg.occurrence)
  const count = countOf(msg.count)
  if (occurrence === null || count === null || occurrence > count) return null
  return {
    id: msg.id,
    old: msg.new,
    new: msg.old,
    prefix: contextOf(msg.prefix, 'end'),
    suffix: contextOf(msg.suffix, 'start'),
    occurrence,
    count,
  }
}

const EDIT_LIMIT = 12
const EDIT_WINDOW_MS = 10_000
const ASK_LIMIT = 3
const ASK_WINDOW_MS = 30_000
const OPEN_TTL_MS = 15 * 60_000
const OPEN_MAX = 8

export class FrameActions {
  private readonly edits: Budget
  private readonly asks: Budget
  private readonly opened = new Map<string, { old: string; at: number }>()

  constructor(private readonly now: () => number = Date.now) {
    this.edits = new Budget(EDIT_LIMIT, EDIT_WINDOW_MS, now)
    this.asks = new Budget(ASK_LIMIT, ASK_WINDOW_MS, now)
  }

  allowed(kind: 'edit' | 'ask' = 'edit'): boolean {
    if (userActivation() !== 'active') return false
    return (kind === 'ask' ? this.asks : this.edits).take()
  }

  open(request: PubEditOpen): boolean {
    if (!this.allowed()) return false
    this.opened.delete(request.id)
    this.opened.set(request.id, { old: request.old, at: this.now() })
    while (this.opened.size > OPEN_MAX) this.opened.delete(this.opened.keys().next().value!)
    return true
  }

  claim(edit: { id: string; old: string }): boolean {
    const opened = this.opened.get(edit.id)
    if (!opened) return false
    this.opened.delete(edit.id)
    return opened.old === edit.old && this.now() - opened.at < OPEN_TTL_MS
  }
}

export interface FramePassage {
  exact: string
  prefix: string
  suffix: string
}

const PASSAGE_MAX = 2000
const PASSAGE_CONTEXT = 64
const WORD_TAIL = /(?:[\p{L}\p{N}\p{M}]+['\u2019])*[\p{L}\p{N}\p{M}]+$/u
const WORD_HEAD = /^[\p{L}\p{N}\p{M}]+(?:['\u2019][\p{L}\p{N}\p{M}]+)*/u
const WORD_CHAR = /[\p{L}\p{N}\p{M}]/u

interface WordReach {
  before: number
  after: number
}

function reachOf(value: unknown): number {
  return typeof value === 'number' && value >= 0 ? Math.floor(value) : PASSAGE_MAX
}

export function wholeWords(passage: FramePassage, reach: WordReach): FramePassage {
  let { exact, prefix, suffix } = passage
  if (WORD_CHAR.test(exact.charAt(0))) {
    const tail = WORD_TAIL.exec(prefix.slice(Math.max(0, prefix.length - reach.before)))?.[0] ?? ''
    exact = tail + exact
    prefix = prefix.slice(0, prefix.length - tail.length)
  }
  if (WORD_CHAR.test(exact.charAt(exact.length - 1))) {
    const head = WORD_HEAD.exec(suffix.slice(0, reach.after))?.[0] ?? ''
    exact += head
    suffix = suffix.slice(head.length)
  }
  return { exact, prefix, suffix }
}

export function framePassage(msg: FrameMessage): FramePassage | null {
  const raw = typeof msg.exact === 'string' ? msg.exact : ''
  const lead = raw.length - raw.trimStart().length
  const exact = raw.trim()
  if (!exact || exact.length > PASSAGE_MAX) return null
  const prefix = typeof msg.prefix === 'string' ? msg.prefix : ''
  const suffix = typeof msg.suffix === 'string' ? msg.suffix : ''
  const trail = raw.length - lead - exact.length
  const snapped = wholeWords(
    {
      exact,
      prefix: lead ? `${prefix}${raw.slice(0, lead)}` : prefix,
      suffix: trail ? `${raw.slice(lead + exact.length)}${suffix}` : suffix,
    },
    { before: reachOf(msg.before) + lead, after: reachOf(msg.after) + trail },
  )
  if (snapped.exact.length > PASSAGE_MAX) return null
  return {
    exact: snapped.exact,
    prefix: snapped.prefix.slice(-PASSAGE_CONTEXT),
    suffix: snapped.suffix.slice(0, PASSAGE_CONTEXT),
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

export interface BpMark {
  sid: string
  top: number
}

const BP_SID = /^bs_[0-9a-f]{16}$/
const BP_MAX = 2000
const BP_EDGE_MAX = 100_000

export function parseBpMarks(msg: FrameMessage): BpMark[] | null {
  if (msg.type !== 'pub-bp-marks' || !Array.isArray(msg.marks)) return null
  if (msg.marks.length > BP_MAX) return null
  const marks: BpMark[] = []
  for (const raw of msg.marks as unknown[]) {
    if (!raw || typeof raw !== 'object') return null
    const { sid, top } = raw as { sid?: unknown; top?: unknown }
    if (typeof sid !== 'string' || !BP_SID.test(sid)) return null
    if (typeof top !== 'number' || !Number.isFinite(top) || top < 0) return null
    marks.push({ sid, top })
  }
  return marks
}

export interface BpSentence {
  id: string
  text: string
}

const BP_TEXT_MAX = 2000

export function bpReport(sentences: readonly BpSentence[] | null | undefined): FrameMessage {
  if (!sentences) return { type: 'pub-bp-report' }
  const out: { sid: string; text: string }[] = []
  for (const { id, text } of sentences) {
    if (out.length >= BP_MAX) break
    if (!BP_SID.test(id) || !text) continue
    out.push({ sid: id, text: text.slice(0, BP_TEXT_MAX) })
  }
  return { type: 'pub-bp-report', sentences: out }
}

export function parseBpEdge(msg: FrameMessage): number | null {
  const edge = msg.edge
  return typeof edge === 'number' && Number.isFinite(edge) && edge >= 0 && edge <= BP_EDGE_MAX
    ? edge
    : null
}
