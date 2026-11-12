import type { Editor } from '@tiptap/core'
import type { Options } from 'modern-screenshot'
import { ApiError } from '../../api/errors'
import { editShown } from './assistant/editPreview'
import { currentTarget } from './assistant/proposal'
import { quoteHighlightKey } from './highlight'
import spec from './typography.json'
import { faceUrl, type Family } from './typography'
import { sessionFetch } from '../../api/sessionExpiry'

export const COVER_WIDTH = 1200
export const COVER_HEIGHT = 630
export const COVER_PADDING = 48
export const COVER_FLOW_WIDTH = 560
export const COVER_TIMEOUT_MS = 3000
export const COVER_MAX_BYTES = 300 * 1024
export const COVER_MAX_NODES = 4000
export const COVER_MAX_CLONE_NODES = 20000
export const COVER_MIN_COLUMN = 90
export const COVER_MIN_HEIGHT = 40
export const COVER_MAX_FONT_BYTES = 900 * 1024

const FONT_PATH = '/static/artifacts/fonts/'
const BLANK_IMAGE = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
const CHROME =
  'button, .ProseMirror-widget, .ProseMirror-gapcursor, .ProseMirror-separator, .collaboration-cursor__caret, [data-cover-skip], .katex-mathml'
const RENDERABLE = 'img, table, hr, svg, canvas'
const QUALITIES = [0.85, 0.7, 0.55, 0.4]

export function coverBlocked(editor: Editor): boolean {
  return Boolean(
    currentTarget(editor) || quoteHighlightKey.getState(editor.state) || editShown(editor),
  )
}

export type CoverRender = (node: HTMLElement, options: Options) => Promise<HTMLCanvasElement>

const lazyRender: CoverRender = async (node, options) => {
  const { domToCanvas } = await import('modern-screenshot')
  return domToCanvas(node, options)
}

export interface CoverInput {
  root: HTMLElement
  mode: 'document' | 'slides'
  isClean: () => boolean
  render?: CoverRender
  timeoutMs?: number
}

interface Run {
  expired: boolean
  overflow: boolean
  cleanup: (() => void) | null
}

const SHRINKABLE = 'img, video, canvas, svg, iframe, pre, table'
const SIZED = 'table, col, td, th'

function isPixels(value: string): boolean {
  return value.endsWith('px')
}

function normalizeClone(clone: HTMLElement, live: HTMLElement): void {
  const nodes = clone.querySelectorAll<HTMLElement>('*')
  const liveImages = live.querySelectorAll('img')
  let image = 0
  for (const el of nodes) {
    const style = el.style
    if (el instanceof HTMLImageElement) {
      const source = liveImages[image]
      image += 1
      if (!(el.getAttribute('src') ?? '').startsWith('data:')) {
        el.src = BLANK_IMAGE
        el.removeAttribute('srcset')
        el.removeAttribute('sizes')
      }
      const box = source?.getBoundingClientRect()
      if (box && box.width > 0 && box.height > 0) {
        style.aspectRatio = `${box.width} / ${box.height}`
      }
      style.height = 'auto'
      el.removeAttribute('height')
    } else {
      if (isPixels(style.width)) style.width = ''
      if (isPixels(style.minWidth)) style.minWidth = ''
      if (isPixels(style.height)) style.height = ''
      if (isPixels(style.minHeight)) style.minHeight = ''
    }
    if (el.matches(SIZED)) el.removeAttribute('width')
    if (el.matches(SHRINKABLE)) style.maxWidth = '100%'
    if (el instanceof HTMLTableElement) {
      style.tableLayout = 'fixed'
      style.width = '100%'
      style.overflow = 'visible'
    } else if (el instanceof HTMLTableCellElement) {
      style.minWidth = '0'
      style.overflowWrap = 'anywhere'
      style.wordBreak = 'break-word'
    } else if (el.tagName === 'PRE') {
      style.whiteSpace = 'pre-wrap'
      style.overflowWrap = 'anywhere'
      style.overflow = 'visible'
    }
  }
  const rootStyle = clone.style
  rootStyle.width = `${COVER_FLOW_WIDTH}px`
  rootStyle.minWidth = '0'
  rootStyle.maxWidth = 'none'
  rootStyle.height = 'auto'
  rootStyle.margin = '0'
  rootStyle.boxSizing = 'border-box'
  rootStyle.overflow = 'visible'
}

function stage(root: HTMLElement, state: Run): HTMLElement {
  const clone = root.cloneNode(true) as HTMLElement
  for (const chrome of clone.querySelectorAll(CHROME)) chrome.remove()
  normalizeClone(clone, root)
  const host = document.createElement('div')
  host.setAttribute('aria-hidden', 'true')
  host.setAttribute('data-cover-skip', '')
  host.style.cssText = `position:fixed;left:-100000px;top:0;width:${COVER_FLOW_WIDTH}px;pointer-events:none`
  host.appendChild(clone)
  const parent = root.parentElement ?? document.body
  parent.appendChild(host)
  state.cleanup = () => host.remove()
  return clone
}

function columnsOf(table: HTMLTableElement): number {
  let widest = 0
  for (const row of table.rows) {
    let columns = 0
    for (const cell of row.cells) columns += cell.colSpan
    widest = Math.max(widest, columns)
  }
  return widest
}

function overflowsFlow(clone: HTMLElement, cropHeight: number, cloneTop: number): boolean {
  for (const table of clone.querySelectorAll('table')) {
    if (top(table, cloneTop) >= cropHeight) continue
    if (columnsOf(table) * COVER_MIN_COLUMN > COVER_FLOW_WIDTH) return true
    const width = Math.max(table.scrollWidth, table.getBoundingClientRect().width)
    if (width > COVER_FLOW_WIDTH + 1) return true
  }
  return false
}

function top(el: Element, rootTop: number): number {
  return el.getBoundingClientRect().top - rootTop
}

function backgroundOf(el: Element): string {
  for (let node: Element | null = el; node; node = node.parentElement) {
    const color = getComputedStyle(node).backgroundColor
    if (color && color !== 'transparent' && !/,\s*0\)$/.test(color)) return color
  }
  return 'white'
}

function bundled(url: string): boolean {
  try {
    const parsed = new URL(url, window.location.href)
    return parsed.origin === window.location.origin && parsed.pathname.startsWith(FONT_PATH)
  } catch {
    return false
  }
}

function toBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer)
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  }
  return btoa(binary)
}

interface Embedded {
  rules: string[]
  bytes: number
}

async function embedFaces(family: Family, faces: Family['faces']): Promise<Embedded | null> {
  const rules: string[] = []
  let bytes = 0
  try {
    for (const face of faces) {
      const url = faceUrl(family, face)
      if (!bundled(url)) return null
      const response = await sessionFetch(url, { credentials: 'same-origin' })
      if (!response.ok) return null
      const buffer = await response.arrayBuffer()
      bytes += buffer.byteLength
      rules.push(
        `@font-face{font-family:"${family.name}";font-style:${face.style};font-weight:${face.weight};` +
          `unicode-range:${face.unicode_range};src:url(data:font/woff2;base64,${toBase64(buffer)}) format("woff2");}`,
      )
    }
  } catch {
    return null
  }
  return rules.length > 0 ? { rules, bytes } : null
}

function hasItalic(root: HTMLElement, rootTop: number, cropHeight: number): boolean {
  let checked = 0
  for (const el of root.querySelectorAll('*')) {
    if (++checked > COVER_MAX_NODES) return false
    if (top(el, rootTop) >= cropHeight) continue
    if (el.matches('em, i, cite, dfn')) return true
    const fontStyle = getComputedStyle(el).fontStyle
    if (fontStyle === 'italic' || fontStyle.startsWith('oblique')) return true
  }
  return false
}

async function fontCss(root: HTMLElement, state: Run, cropHeight: number): Promise<string> {
  const style = getComputedStyle(root)
  const used = `${style.fontFamily} ${style.getPropertyValue('--agnes-heading-font')}`
  const families = Object.values(spec.families as Record<string, Family>)
  const italic = hasItalic(root, root.getBoundingClientRect().top, cropHeight)
  const subsets = (face: Family['faces'][number]) =>
    face.subset === 'latin' || face.subset === 'latin-ext'
  const rules: string[] = []
  let total = 0
  for (const family of families.filter((candidate) => used.includes(candidate.name))) {
    if (state.expired) break
    const upright = await embedFaces(
      family,
      family.faces.filter((f) => f.style === 'normal' && subsets(f)),
    )
    if (!upright || total + upright.bytes > COVER_MAX_FONT_BYTES) continue
    total += upright.bytes
    rules.push(...upright.rules)
    if (!italic || state.expired) continue
    const slanted = await embedFaces(
      family,
      family.faces.filter((f) => f.style === 'italic' && subsets(f)),
    )
    if (!slanted || total + slanted.bytes > COVER_MAX_FONT_BYTES) continue
    total += slanted.bytes
    rules.push(...slanted.rules)
  }
  return rules.join('\n')
}

function katexFamilies(root: HTMLElement, rootTop: number, cropHeight: number): Set<string> {
  const used = new Set<string>()
  let checked = 0
  for (const el of root.querySelectorAll('.katex, .katex *')) {
    if (++checked > COVER_MAX_NODES) break
    if (top(el, rootTop) >= cropHeight) continue
    const first = getComputedStyle(el).fontFamily.split(',')[0]?.trim().replace(/["']/g, '')
    if (first?.startsWith('KaTeX_')) used.add(first)
  }
  return used
}

async function katexFontCss(
  root: HTMLElement,
  state: Run,
  cropHeight: number,
): Promise<string | null> {
  const families = katexFamilies(root, root.getBoundingClientRect().top, cropHeight)
  if (families.size === 0) return ''
  const rules: string[] = []
  let bytes = 0
  try {
    for (const sheet of Array.from(document.styleSheets)) {
      for (const rule of Array.from(sheet.cssRules)) {
        if (!(rule instanceof CSSFontFaceRule)) continue
        const family = rule.style.getPropertyValue('font-family').replace(/["']/g, '').trim()
        if (!families.has(family)) continue
        const source = /url\(["']?([^"')]+\.woff2)["']?\)/.exec(rule.style.getPropertyValue('src'))
        if (!source?.[1]) continue
        const url = new URL(source[1], sheet.href ?? window.location.href)
        if (url.origin !== window.location.origin || state.expired) return null
        const response = await sessionFetch(url.href, { credentials: 'same-origin' })
        if (!response.ok) return null
        const buffer = await response.arrayBuffer()
        bytes += buffer.byteLength
        if (bytes > COVER_MAX_FONT_BYTES) return null
        rules.push(
          `@font-face{font-family:"${family}";font-style:${rule.style.getPropertyValue('font-style') || 'normal'};` +
            `font-weight:${rule.style.getPropertyValue('font-weight') || 'normal'};` +
            `src:url(data:font/woff2;base64,${toBase64(buffer)}) format("woff2");}`,
        )
      }
    }
  } catch {
    return null
  }
  return rules.join('\n')
}

async function fetchAllowed(url: string): Promise<string | false> {
  if (url.startsWith('data:') || bundled(url)) return false
  return BLANK_IMAGE
}

function encode(canvas: HTMLCanvasElement): string | null {
  for (const quality of QUALITIES) {
    const url = canvas.toDataURL('image/jpeg', quality)
    const payload = url.slice(url.indexOf(',') + 1)
    if ((payload.length * 3) / 4 <= COVER_MAX_BYTES) return url
  }
  return null
}

async function run(input: CoverInput, state: Run): Promise<string | null> {
  const { root, mode } = input
  if (!input.isClean()) return null
  const width = root.getBoundingClientRect().width
  const renderable = (root.textContent ?? '').trim() || root.querySelector(RENDERABLE)
  if (width < 100 || !renderable) return null
  if (root.querySelectorAll('*').length > COVER_MAX_CLONE_NODES) return null
  const background = backgroundOf(root)
  const clone = stage(root, state)
  void clone.offsetHeight
  if (typeof document !== 'undefined' && document.fonts) {
    await document.fonts.ready.catch(() => undefined)
  }
  if (state.expired) return null
  const inner = COVER_WIDTH - 2 * COVER_PADDING
  const scale = inner / COVER_FLOW_WIDTH
  const cloneTop = clone.getBoundingClientRect().top
  let cropHeight = (COVER_HEIGHT - 2 * COVER_PADDING) / scale
  if (mode === 'slides') {
    const rule = clone.querySelector('hr')
    if (rule) cropHeight = Math.min(cropHeight, top(rule, cloneTop))
  }
  cropHeight = Math.floor(cropHeight)
  if (cropHeight < COVER_MIN_HEIGHT) return null
  for (const opaque of clone.querySelectorAll('[data-opaque]')) {
    if (top(opaque, cloneTop) < cropHeight) return null
  }
  for (const figure of clone.querySelectorAll('[data-agnes-diagram]')) {
    if (top(figure, cloneTop) >= cropHeight) continue
    const image = figure.querySelector('img')
    if (!image) return null
    if (typeof image.decode === 'function') await image.decode().catch(() => undefined)
    if (state.expired || !image.complete || image.naturalWidth === 0) return null
  }
  if (overflowsFlow(clone, cropHeight, cloneTop)) return null
  const mathFonts = await katexFontCss(clone, state, cropHeight)
  if (mathFonts === null || state.expired) return null
  let visited = 0
  const options: Options = {
    width: COVER_FLOW_WIDTH,
    height: cropHeight,
    scale,
    backgroundColor: background,
    font: { cssText: `${await fontCss(clone, state, cropHeight)}\n${mathFonts}` },
    fetchFn: fetchAllowed,
    fetch: { placeholderImage: BLANK_IMAGE },
    timeout: COVER_TIMEOUT_MS,
    onCloneEachNode: (cloned) => {
      if (cloned instanceof HTMLElement) {
        cloned.style.outline = 'none'
        cloned.classList.remove('ProseMirror-selectednode')
      }
    },
    filter: (node) => {
      if (state.expired) return false
      if (node instanceof Element) {
        if (node.matches(CHROME)) return false
        if (node !== clone && top(node, cloneTop) >= cropHeight) return false
      }
      if (++visited > COVER_MAX_NODES) {
        state.overflow = true
        return false
      }
      return true
    },
  }
  const canvas = await (input.render ?? lazyRender)(clone, options)
  if (state.expired || state.overflow || !input.isClean()) {
    canvas.width = 0
    return null
  }
  const out = document.createElement('canvas')
  out.width = COVER_WIDTH
  out.height = COVER_HEIGHT
  const context = out.getContext('2d')
  if (!context) return null
  context.fillStyle = options.backgroundColor ?? 'white'
  context.fillRect(0, 0, COVER_WIDTH, COVER_HEIGHT)
  context.drawImage(canvas, COVER_PADDING, COVER_PADDING, inner, canvas.height)
  canvas.width = 0
  const url = encode(out)
  out.width = 0
  return url
}

export async function captureCover(input: CoverInput): Promise<string | null> {
  const state: Run = { expired: false, overflow: false, cleanup: null }
  let timer: ReturnType<typeof setTimeout> | undefined
  const budget = new Promise<null>((resolve) => {
    timer = setTimeout(() => resolve(null), input.timeoutMs ?? COVER_TIMEOUT_MS)
  })
  try {
    return await Promise.race([run(input, state).catch(() => null), budget])
  } finally {
    state.expired = true
    state.cleanup?.()
    clearTimeout(timer)
  }
}

export async function publishWithCover<B extends object, T>(
  publish: (body: B & { snapshot_cover?: string }) => Promise<T>,
  body: B,
  capture: () => Promise<string | null>,
): Promise<T> {
  const snapshot = await capture().catch(() => null)
  if (!snapshot) return publish(body)
  try {
    return await publish({ ...body, snapshot_cover: snapshot })
  } catch (error) {
    if (error instanceof ApiError && error.status === 413) return publish(body)
    throw error
  }
}
