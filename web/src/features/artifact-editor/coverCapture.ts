import type { Options } from 'modern-screenshot'
import { ApiError } from '../../api/errors'
import spec from './typography.json'
import { faceUrl, type Family } from './typography'

export const COVER_WIDTH = 1200
export const COVER_HEIGHT = 630
export const COVER_PADDING = 48
export const COVER_TIMEOUT_MS = 3000
export const COVER_MAX_BYTES = 300 * 1024
export const COVER_MAX_NODES = 4000
export const COVER_MIN_HEIGHT = 40
export const COVER_MAX_FONT_BYTES = 900 * 1024

const FONT_PATH = '/static/artifacts/fonts/'
const BLANK_IMAGE = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
const CHROME =
  'button, .ProseMirror-widget, .ProseMirror-gapcursor, .ProseMirror-separator, .collaboration-cursor__caret, [data-cover-skip]'
const RENDERABLE = 'img, table, hr, svg, canvas'
const QUALITIES = [0.85, 0.7, 0.55, 0.4]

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
      const response = await fetch(url, { credentials: 'same-origin' })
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
  const rootRect = root.getBoundingClientRect()
  const width = rootRect.width
  const renderable = (root.textContent ?? '').trim() || root.querySelector(RENDERABLE)
  if (width < 100 || !renderable) return null
  const inner = COVER_WIDTH - 2 * COVER_PADDING
  const scale = inner / width
  let cropHeight = (COVER_HEIGHT - 2 * COVER_PADDING) / scale
  if (mode === 'slides') {
    const rule = root.querySelector('hr')
    if (rule) cropHeight = Math.min(cropHeight, top(rule, rootRect.top))
  }
  cropHeight = Math.floor(cropHeight)
  if (cropHeight < COVER_MIN_HEIGHT) return null
  for (const opaque of root.querySelectorAll('[data-opaque]')) {
    if (top(opaque, rootRect.top) < cropHeight) return null
  }
  if (typeof document !== 'undefined' && document.fonts) {
    await document.fonts.ready.catch(() => undefined)
  }
  let visited = 0
  const options: Options = {
    width,
    height: cropHeight,
    scale,
    backgroundColor: backgroundOf(root),
    font: { cssText: await fontCss(root, state, cropHeight) },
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
        if (node !== root && top(node, rootRect.top) >= cropHeight) return false
      }
      if (++visited > COVER_MAX_NODES) {
        state.overflow = true
        return false
      }
      return true
    },
  }
  const canvas = await (input.render ?? lazyRender)(root, options)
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
  const state: Run = { expired: false, overflow: false }
  let timer: ReturnType<typeof setTimeout> | undefined
  const budget = new Promise<null>((resolve) => {
    timer = setTimeout(() => resolve(null), input.timeoutMs ?? COVER_TIMEOUT_MS)
  })
  try {
    return await Promise.race([run(input, state).catch(() => null), budget])
  } finally {
    state.expired = true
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
