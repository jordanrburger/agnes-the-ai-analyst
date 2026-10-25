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

const FONT_PATH = '/static/artifacts/fonts/'
const BLANK_IMAGE = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
const CHROME =
  'button, .ProseMirror-widget, .ProseMirror-gapcursor, .ProseMirror-separator, .collaboration-cursor__caret, [data-cover-skip]'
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

function fontCss(root: HTMLElement): string {
  const style = getComputedStyle(root)
  const used = `${style.fontFamily} ${style.getPropertyValue('--agnes-heading-font')}`
  const families = Object.values(spec.families as Record<string, Family>)
  return families
    .filter((family) => used.includes(family.name))
    .flatMap((family) =>
      family.faces.map(
        (face) =>
          `@font-face{font-family:"${family.name}";font-style:${face.style};font-weight:${face.weight};` +
          `unicode-range:${face.unicode_range};src:url(${faceUrl(family, face)}) format("woff2");}`,
      ),
    )
    .join('\n')
}

async function fetchAllowed(url: string): Promise<string | false> {
  if (url.startsWith('data:')) return false
  try {
    const parsed = new URL(url, window.location.href)
    const bundled =
      parsed.origin === window.location.origin && parsed.pathname.startsWith(FONT_PATH)
    return bundled ? false : BLANK_IMAGE
  } catch {
    return BLANK_IMAGE
  }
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
  if (width < 100 || !(root.textContent ?? '').trim()) return null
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
    font: { cssText: fontCss(root) },
    fetchFn: fetchAllowed,
    fetch: { placeholderImage: BLANK_IMAGE },
    timeout: COVER_TIMEOUT_MS,
    filter: (node) => {
      if (state.expired) return false
      if (++visited > COVER_MAX_NODES) {
        state.overflow = true
        return false
      }
      if (!(node instanceof Element)) return true
      if (node.matches(CHROME)) return false
      if (node !== root && top(node, rootRect.top) >= cropHeight) return false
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
