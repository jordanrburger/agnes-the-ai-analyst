import { mergeAttributes } from '@tiptap/core'
import { Image } from '@tiptap/extension-image'
import type { Node as PmNode } from '@tiptap/pm/model'
import type { NodeView } from '@tiptap/pm/view'

export const IMAGE_DATA_URL = /^data:image\/(?:png|jpeg|gif|webp);base64,/i
export const MIN_IMAGE_WIDTH = 10
export const MAX_IMAGE_WIDTH = 100
const KEY_STEP = 5

const IMAGE_STYLE = 'max-width:100%;height:auto;border-radius:var(--ds-radius-sm)'
const INERT_IMAGE_STYLE =
  'display:inline-block;padding:.25rem .5rem;border-radius:var(--ds-radius-sm);background:var(--ds-surface-sunken);color:var(--ds-text-muted);font-size:.8125rem'
const HANDLE_STYLE =
  'position:absolute;right:-6px;bottom:-6px;width:14px;height:14px;padding:0;border:2px solid var(--ds-surface);border-radius:50%;background:var(--ds-primary);cursor:nwse-resize;touch-action:none;display:none'
const SIZED_IMAGE =
  /^!\[((?:[^[\]\\]|\\.)*)\]\(\s*(<[^>\n]*>|[^\s()<>]*)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\)\{width=([1-9][0-9]|100)%\}/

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

function inertImage(node: PmNode): HTMLElement {
  const alt = String(node.attrs.alt ?? '').trim()
  const span = document.createElement('span')
  span.setAttribute('style', INERT_IMAGE_STYLE)
  span.textContent = `Image from another site, not shown${alt ? `: ${alt}` : ''}`
  return span
}

class ResizableImageView implements NodeView {
  dom: HTMLElement
  private img: HTMLImageElement | null = null
  private handle: HTMLButtonElement | null = null
  private node: PmNode
  private dragging = false

  constructor(
    node: PmNode,
    private readonly getPos: () => number | undefined,
    private readonly isEditable: () => boolean,
    private readonly commit: (pos: number, width: number | null) => void,
  ) {
    this.node = node
    if (!IMAGE_DATA_URL.test(String(node.attrs.src ?? ''))) {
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
    this.buildHandle(wrapper)
    this.sync()
  }

  private sync() {
    if (!this.img) return
    const { src, alt, title } = this.node.attrs
    if (this.img.getAttribute('src') !== src) this.img.setAttribute('src', String(src))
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
    handle.setAttribute('style', HANDLE_STYLE)
    handle.addEventListener('pointerdown', (event) => this.startDrag(event))
    handle.addEventListener('keydown', (event) => this.nudge(event))
    wrapper.append(handle)
    this.handle = handle
  }

  private startDrag(event: PointerEvent) {
    const handle = this.handle
    const column = this.dom.parentElement?.getBoundingClientRect().width ?? 0
    if (!handle || column <= 0) return
    event.preventDefault()
    event.stopPropagation()
    const startX = event.clientX
    const startWidth = this.dom.getBoundingClientRect().width
    let current = validWidth(this.node.attrs.width) ?? MAX_IMAGE_WIDTH
    this.dragging = true
    handle.setPointerCapture?.(event.pointerId)
    const move = (next: PointerEvent) => {
      current = clampWidth(((startWidth + next.clientX - startX) / column) * 100)
      this.applyWidth(current)
    }
    const end = () => {
      this.dragging = false
      handle.removeEventListener('pointermove', move)
      handle.removeEventListener('pointerup', end)
      handle.removeEventListener('pointercancel', end)
      const pos = this.getPos()
      if (pos !== undefined) this.commit(pos, current >= MAX_IMAGE_WIDTH ? null : current)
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
    if (pos === undefined) return
    const next = clampWidth((validWidth(this.node.attrs.width) ?? MAX_IMAGE_WIDTH) + delta)
    this.commit(pos, next >= MAX_IMAGE_WIDTH ? null : next)
  }

  update(node: PmNode): boolean {
    if (node.type !== this.node.type) return false
    if (IMAGE_DATA_URL.test(String(node.attrs.src ?? '')) !== (this.img !== null)) return false
    this.node = node
    this.sync()
    return true
  }

  selectNode() {
    if (!this.isEditable()) return
    if (this.handle) this.handle.style.display = 'block'
    this.dom.style.outline = '2px solid var(--ds-primary)'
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

export const ResizableImage = Image.extend({
  addAttributes() {
    return {
      src: { default: null },
      alt: { default: null },
      title: { default: null },
      width: {
        default: null,
        parseHTML: () => null,
        renderHTML: () => ({}),
      },
    }
  },

  renderHTML({ node, HTMLAttributes }) {
    const src = String(node.attrs.src ?? '')
    if (IMAGE_DATA_URL.test(src)) {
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
      )
  },

  markdownTokenizer: {
    name: 'sizedImage',
    level: 'inline',
    start: (src: string) => src.indexOf('!['),
    tokenize: (src: string) => {
      const match = SIZED_IMAGE.exec(src)
      if (!match) return undefined
      return {
        type: 'image',
        raw: match[0],
        href: (match[2] ?? '').replace(/^<|>$/g, ''),
        text: match[1] ?? '',
        title: match[3] ?? null,
        width: Number(match[4]),
      }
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
