import { mergeAttributes } from '@tiptap/core'
import { Image, type ImageOptions } from '@tiptap/extension-image'
import type { JSONContent } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import type { NodeView } from '@tiptap/pm/view'
import { assetHash, isAssetMarker, previewUrl } from './assets'

export const IMAGE_DATA_URL = /^data:image\/(?:png|jpeg|gif|webp);base64,/i
export const MIN_IMAGE_WIDTH = 10
export const MAX_IMAGE_WIDTH = 100
const KEY_STEP = 5

const IMAGE_STYLE = 'max-width:100%;height:auto;border-radius:var(--ds-radius-sm)'
const INERT_IMAGE_STYLE =
  'display:inline-block;padding:.25rem .5rem;border-radius:var(--ds-radius-sm);background:var(--ds-surface-sunken);color:var(--ds-text-muted);font-size:.8125rem'
const HANDLE_STYLE =
  'position:absolute;right:-6px;bottom:-6px;width:14px;height:14px;padding:0;border:2px solid var(--ds-surface);border-radius:var(--ds-radius-pill);background:var(--ds-state-selected-line);cursor:nwse-resize;touch-action:none;display:none'
const SIZE_ATTR = /[)\]]\{width=([1-9][0-9]|100)%\}/
const WIDTH_STYLE = /^([1-9][0-9]|100)%$/
const LOOKALIKE = /^\{width=/
const ESCAPE_MARK = '\uE000'

export function clampWidth(value: number): number {
  return Math.min(MAX_IMAGE_WIDTH, Math.max(MIN_IMAGE_WIDTH, Math.round(value)))
}

export function validWidth(value: unknown): number | null {
  const number = typeof value === 'string' ? Number(value) : value
  return typeof number === 'number' &&
    Number.isInteger(number) &&
    number >= MIN_IMAGE_WIDTH &&
    number <= MAX_IMAGE_WIDTH
    ? number
    : null
}

export function shownSrc(src: unknown, artifactId: string | null): string | null {
  const text = String(src ?? '')
  if (IMAGE_DATA_URL.test(text)) return text
  const hash = assetHash(text)
  return hash && artifactId ? previewUrl(artifactId, hash) : null
}

function inertImage(node: PmNode, missing = false): HTMLElement {
  const alt = String(node.attrs.alt ?? '').trim()
  const span = document.createElement('span')
  span.setAttribute('style', INERT_IMAGE_STYLE)
  span.textContent = `${missing ? 'Image not available' : 'Image from another site, not shown'}${alt ? `: ${alt}` : ''}`
  return span
}

class ResizableImageView implements NodeView {
  dom: HTMLElement
  private img: HTMLImageElement | null = null
  private handle: HTMLButtonElement | null = null
  private node: PmNode
  private dragging = false
  private broken = false

  constructor(
    node: PmNode,
    private readonly getPos: () => number | undefined,
    private readonly isEditable: () => boolean,
    private readonly commit: (pos: number, width: number | null) => void,
    private readonly artifactId: () => string | null,
  ) {
    this.node = node
    if (shownSrc(node.attrs.src, artifactId()) === null) {
      this.dom = inertImage(node)
      return
    }
    const wrapper = document.createElement('span')
    wrapper.setAttribute(
      'style',
      'display:inline-block;position:relative;max-width:100%;line-height:0;vertical-align:bottom',
    )
    const img = document.createElement('img')
    img.draggable = false
    img.setAttribute('style', `${IMAGE_STYLE};display:block;width:100%`)
    wrapper.append(img)
    this.img = img
    this.dom = wrapper
    if (isAssetMarker(node.attrs.src)) {
      img.addEventListener('error', () => {
        this.broken = true
        img.style.display = 'none'
        this.handle?.remove()
        this.handle = null
        wrapper.append(inertImage(this.node, true))
      })
    }
    this.buildHandle(wrapper)
    this.sync()
  }

  private sync() {
    if (!this.img) return
    const { alt, title } = this.node.attrs
    const src = shownSrc(this.node.attrs.src, this.artifactId())
    if (src !== null && this.img.getAttribute('src') !== src) this.img.setAttribute('src', src)
    this.img.setAttribute('alt', String(alt ?? ''))
    if (title) this.img.setAttribute('title', String(title))
    else this.img.removeAttribute('title')
    this.applyWidth(validWidth(this.node.attrs.width))
  }

  private applyWidth(width: number | null) {
    this.dom.style.width = width ? `${width}%` : ''
  }

  private buildHandle(wrapper: HTMLElement) {
    const handle = document.createElement('button')
    handle.type = 'button'
    handle.setAttribute('aria-label', 'Resize image')
    handle.title = 'Drag to resize, or use the left and right arrow keys'
    handle.setAttribute('style', HANDLE_STYLE)
    handle.addEventListener('pointerdown', (event) => this.startDrag(event))
    handle.addEventListener('keydown', (event) => this.nudge(event))
    handle.addEventListener('focus', () => {
      if (handle.matches(':focus-visible')) {
        handle.style.outline = 'var(--ds-focus-outline)'
        handle.style.outlineOffset = 'var(--ds-focus-outline-offset)'
        handle.style.boxShadow = 'var(--ds-focus-halo)'
      }
    })
    handle.addEventListener('blur', () => {
      handle.style.outline = ''
      handle.style.outlineOffset = ''
      handle.style.boxShadow = ''
    })
    wrapper.append(handle)
    this.handle = handle
  }

  private renderedPercent(): number | null {
    const column = this.dom.parentElement?.getBoundingClientRect().width ?? 0
    if (column <= 0) return null
    return clampWidth((this.dom.getBoundingClientRect().width / column) * 100)
  }

  private startDrag(event: PointerEvent) {
    const handle = this.handle
    const column = this.dom.parentElement?.getBoundingClientRect().width ?? 0
    const start = validWidth(this.node.attrs.width) ?? this.renderedPercent()
    if (!handle || column <= 0 || start === null) return
    event.preventDefault()
    event.stopPropagation()
    const original = validWidth(this.node.attrs.width)
    const startX = event.clientX
    const startPx = (start / 100) * column
    let current = start
    this.dragging = true
    handle.setPointerCapture?.(event.pointerId)
    const move = (next: PointerEvent) => {
      current = clampWidth(((startPx + next.clientX - startX) / column) * 100)
      this.applyWidth(current)
    }
    const end = () => {
      this.dragging = false
      handle.removeEventListener('pointermove', move)
      handle.removeEventListener('pointerup', end)
      handle.removeEventListener('pointercancel', end)
      const pos = this.getPos()
      if (pos === undefined) return
      if (current === start) this.applyWidth(original)
      else this.commit(pos, current)
    }
    handle.addEventListener('pointermove', move)
    handle.addEventListener('pointerup', end)
    handle.addEventListener('pointercancel', end)
  }

  private nudge(event: KeyboardEvent) {
    const delta = event.key === 'ArrowRight' ? KEY_STEP : event.key === 'ArrowLeft' ? -KEY_STEP : 0
    if (!delta) return
    event.preventDefault()
    const pos = this.getPos()
    const base = validWidth(this.node.attrs.width) ?? this.renderedPercent()
    if (pos === undefined || base === null) return
    const next = clampWidth(base + delta)
    if (next !== base) this.commit(pos, next)
  }

  update(node: PmNode): boolean {
    if (node.type !== this.node.type) return false
    if (this.broken && node.attrs.src !== this.node.attrs.src) return false
    if ((shownSrc(node.attrs.src, this.artifactId()) !== null) !== (this.img !== null)) return false
    this.node = node
    this.sync()
    return true
  }

  selectNode() {
    if (!this.isEditable()) return
    if (this.handle) this.handle.style.display = 'block'
    this.dom.style.outline = 'var(--ds-focus-outline)'
  }

  deselectNode() {
    if (this.handle) this.handle.style.display = 'none'
    this.dom.style.outline = ''
  }

  stopEvent(event: Event): boolean {
    return this.dragging || (this.handle !== null && event.target === this.handle)
  }

  ignoreMutation(): boolean {
    return true
  }
}

export const ResizableImage = Image.extend<ImageOptions & { artifactId: () => string | null }>({
  addOptions() {
    return { ...(this.parent?.() as ImageOptions), artifactId: () => null }
  },

  addAttributes() {
    return {
      src: { default: null },
      alt: { default: null },
      title: { default: null },
      width: {
        default: null,
        parseHTML: (element: HTMLElement) => {
          const match = WIDTH_STYLE.exec(element.style.width)
          return match ? Number(match[1]) : null
        },
        renderHTML: () => ({}),
      },
    }
  },

  renderHTML({ node, HTMLAttributes }) {
    const src = String(node.attrs.src ?? '')
    if (isAssetMarker(src) || IMAGE_DATA_URL.test(src)) {
      const width = validWidth(node.attrs.width)
      const style = width ? `${IMAGE_STYLE};width:${width}%` : IMAGE_STYLE
      return ['img', mergeAttributes(HTMLAttributes, { style })]
    }
    const alt = String(node.attrs.alt ?? '').trim()
    return [
      'span',
      { style: INERT_IMAGE_STYLE },
      `Image from another site, not shown${alt ? `: ${alt}` : ''}`,
    ]
  },

  addNodeView() {
    return ({ node, getPos, editor }) =>
      new ResizableImageView(
        node,
        () => (typeof getPos === 'function' ? getPos() : undefined),
        () => editor.isEditable,
        (pos, width) => {
          const current = editor.state.doc.nodeAt(pos)
          if (!current || current.type.name !== 'image') return
          editor.view.dispatch(
            editor.state.tr.setNodeMarkup(pos, undefined, { ...current.attrs, width }),
          )
        },
        () => this.options.artifactId(),
      )
  },

  markdownTokenizer: {
    name: 'sizedImage',
    level: 'inline',
    start: (src: string) => src.indexOf('!['),
    tokenize: (src, _tokens, helpers) => {
      if (!src.startsWith('![')) return undefined
      const found = SIZE_ATTR.exec(src)
      if (!found) return undefined
      const end = found.index + found[0].length
      const image = src.slice(0, end - found[0].length + 1)
      if (image.indexOf('![', 2) >= 0) return undefined
      const parsed = helpers.inlineTokens(image)
      const only = parsed.length === 1 ? parsed[0] : undefined
      if (!only || only.type !== 'image' || only.raw !== image) return undefined
      return { ...only, type: 'image', raw: src.slice(0, end), width: Number(found[1]) }
    },
  },

  parseMarkdown: (token, helpers) =>
    helpers.createNode('image', {
      src: token.href,
      title: token.title,
      alt: token.text,
      width: validWidth((token as { width?: unknown }).width),
    }),

  renderMarkdown: (node) => {
    const src = node.attrs?.src ?? ''
    const alt = node.attrs?.alt ?? ''
    const title = node.attrs?.title ?? ''
    const width = validWidth(node.attrs?.width)
    const image = title ? `![${alt}](${src} "${title}")` : `![${alt}](${src})`
    return width ? `${image}{width=${width}%}` : image
  },
})

function lookalikeText(node: JSONContent): boolean {
  return (
    node.type === 'text' &&
    LOOKALIKE.test(node.text ?? '') &&
    !(node.marks ?? []).some((mark) => mark.type === 'code')
  )
}

export function protectSizeLookalikes(node: JSONContent): JSONContent {
  if (!node.content) return node
  const content = node.content.map((child, index) => {
    const previous = node.content?.[index - 1]
    if (previous?.type === 'image' && lookalikeText(child) && !validWidth(previous.attrs?.width)) {
      return { ...child, text: `${ESCAPE_MARK}${(child.text ?? '').slice(1)}` }
    }
    return protectSizeLookalikes(child)
  })
  return { ...node, content }
}

export function restoreSizeLookalikes(markdown: string): string {
  return markdown.split(ESCAPE_MARK).join('\\{')
}
