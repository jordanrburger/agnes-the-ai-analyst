import { MATH_NODES, leafTextOf } from '../mathNodes'
import type { Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { parseFigure } from '../diagramSvg'
import { serializeContent } from '../document'
import { blockType } from './slides'
import { maxDocumentChars } from './summary'

export const MAX_OUTLINE_BLOCKS = 1000
const EXCERPT_CHARS = 120
const LABEL_PARTS = 5

export interface OutlineBlock {
  type: string
  replaceable: boolean
  markdown?: string
  label?: string
}

export interface Outline {
  blocks: OutlineBlock[]
  doc: PmNode
}

function isDataImage(node: PmNode): boolean {
  return (
    node.type.name === 'image' &&
    String(node.attrs.src ?? '')
      .trim()
      .toLowerCase()
      .startsWith('data:')
  )
}

function holdsUnrewritable(node: PmNode): boolean {
  let found = false
  node.descendants((child) => {
    if (found) return false
    if (child.type.name === 'opaqueBlock' || isDataImage(child)) found = true
    return !found
  })
  return found
}

export function isReplaceable(node: PmNode): boolean {
  const name = node.type.name
  if (name === 'opaqueBlock' || name === 'horizontalRule') return false
  return !holdsUnrewritable(node)
}

export function figureOf(node: PmNode) {
  return node.type.name === 'opaqueBlock' && node.attrs.kind === 'html'
    ? parseFigure(String(node.attrs.raw ?? ''))
    : null
}

export function clip(text: string, limit: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  const chars = Array.from(flat)
  return chars.length > limit ? `${chars.slice(0, limit).join('')}…` : flat
}

export function plainOf(node: PmNode): string {
  if (MATH_NODES.has(node.type.name)) return String(node.attrs.raw ?? '')
  return node.textBetween(0, node.content.size, ' ', leafTextOf)
}

function opaqueLabel(node: PmNode): string {
  const figure = figureOf(node)
  if (figure) return `Diagram: ${figure.caption}`
  return node.attrs.kind === 'html' ? 'Embedded HTML' : 'Embedded diagram'
}

const TYPE_NAME: Record<string, string> = {
  heading: 'Heading',
  paragraph: 'Paragraph',
  list: 'List',
  table: 'Table',
  image: 'Image',
  code: 'Code',
  quote: 'Quote',
  rule: 'Horizontal rule',
}

export function blockLabel(node: PmNode): string {
  const name = node.type.name
  if (name === 'opaqueBlock') return opaqueLabel(node)
  if (name === 'horizontalRule') return 'Horizontal rule'
  const parts: string[] = []
  const text = clip(plainOf(node), EXCERPT_CHARS)
  const kind = blockType(node)
  if (text) parts.push(`${TYPE_NAME[kind] ?? 'Block'}: ${text}`)
  node.descendants((child) => {
    if (parts.length >= LABEL_PARTS) return false
    if (child.type.name === 'image') {
      parts.push(`Image: ${clip(String(child.attrs.alt ?? ''), 60) || 'untitled'}`)
    } else if (child.type.name === 'opaqueBlock') {
      parts.push(opaqueLabel(child))
    }
    return true
  })
  return parts.length > 0 ? parts.join(' | ') : (TYPE_NAME[kind] ?? 'Block')
}

function typeOf(node: PmNode): string {
  return figureOf(node) ? 'diagram' : blockType(node)
}

function markdownOf(editor: Editor, node: PmNode): string {
  return serializeContent(editor, { type: 'doc', content: [node.toJSON()] }).replace(/\n+$/, '')
}

export function buildBlocks(editor: Editor): Outline | null {
  const doc = editor.state.doc
  if (doc.childCount === 0 || doc.childCount > MAX_OUTLINE_BLOCKS) return null
  const limit = maxDocumentChars()
  const blocks: OutlineBlock[] = []
  let size = 0
  let over = false
  doc.forEach((node) => {
    if (over) return
    const replaceable = isReplaceable(node)
    const text = replaceable ? markdownOf(editor, node) : blockLabel(node)
    size += Array.from(text).length
    if (size > limit) {
      over = true
      return
    }
    const type = typeOf(node)
    blocks.push(
      replaceable ? { type, replaceable, markdown: text } : { type, replaceable, label: text },
    )
  })
  return over ? null : { blocks, doc }
}
