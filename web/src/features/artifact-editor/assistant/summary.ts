import { Extension, type Editor, type JSONContent } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { serializeContent } from '../document'
import { MATH_NODES } from '../mathNodes'
import { emphasisNodes } from './emphasis'
import { currentBrand } from '../../../brand'

let documentCharLimit = 16000

export function setDocumentCharLimit(limit: number): void {
  if (Number.isInteger(limit) && limit > 0) documentCharLimit = limit
}

export function maxDocumentChars(): number {
  return documentCharLimit
}
export const TOO_LONG =
  'This document is too long for a summary. Select a part and use the selection actions.'
export const nothingToSummarize = (brand: string) =>
  `Write something first, then ask ${brand} for a summary.`

const DROPPED: ReadonlySet<string> = new Set(['codeBlock', 'opaqueBlock', 'horizontalRule'])
const KEEP_EMPTY: ReadonlySet<string> = new Set(['paragraph', 'heading'])

export type DocumentText = { ok: true; text: string } | { ok: false; reason: string }

function isCode(node: JSONContent): boolean {
  return (node.marks ?? []).some((mark) => mark.type === 'code')
}

function imageAlt(node: JSONContent): string {
  return String(node.attrs?.alt ?? '').trim()
}

const WEB_ADDRESS = /\b(?:(?:https?|ftp):\/\/|www\.|mailto:)\S*/gi

function scrub(text: string): string {
  return text.replace(WEB_ADDRESS, '')
}

const INLINE: ReadonlySet<string> = new Set(['text', 'image', 'hardBreak', 'mathInline'])

function rawOf(node: JSONContent): string {
  const type = String(node.type)
  if (DROPPED.has(type)) return ''
  if (type === 'text') return isCode(node) ? '' : String(node.text ?? '')
  if (type === 'image') return imageAlt(node)
  if (type === 'hardBreak') return ' '
  if (type === 'mathInline' || type === 'mathBlock') return String(node.attrs?.raw ?? '')
  const children = node.content ?? []
  if (children.every((child) => INLINE.has(String(child.type)))) return children.map(rawOf).join('')
  return children
    .map(rawOf)
    .filter((part) => part.trim())
    .join(' ')
}

function plainOf(node: JSONContent): string {
  return scrub(rawOf(node)).replace(/\s+/g, ' ').trim()
}

function tableRows(node: JSONContent, separator: string): JSONContent[] {
  const rows: JSONContent[] = []
  for (const row of node.content ?? []) {
    const cells = (row.content ?? []).map(plainOf)
    const text = (separator === ' ' ? cells.filter((cell) => cell) : cells).join(separator).trim()
    if (text) rows.push({ type: 'paragraph', content: [{ type: 'text', text }] })
  }
  return rows
}

function visible(node: JSONContent, separator = ' '): JSONContent[] {
  const type = String(node.type)
  if (DROPPED.has(type)) return []
  if (type === 'text' || type === 'image') {
    const text = plainOf(node)
    return text ? [{ type: 'text', text }] : []
  }
  if (type === 'paragraph' || type === 'heading') {
    const text = plainOf(node)
    return [{ ...node, content: text ? [{ type: 'text', text }] : [] }]
  }
  if (type === 'table') return tableRows(node, separator)
  if (!node.content) return [node]
  const content = node.content.flatMap((child) => visible(child, separator))
  if (content.length === 0 && !KEEP_EMPTY.has(type) && type !== 'doc') return []
  return [{ ...node, content }]
}

export function documentText(editor: Editor): DocumentText {
  const content = (editor.getJSON().content ?? []).flatMap((node) => visible(node))
  const text = serializeContent(editor, { type: 'doc', content }, false)
  if (!text.trim()) return { ok: false, reason: nothingToSummarize(currentBrand().full) }
  if (Array.from(text).length > documentCharLimit) return { ok: false, reason: TOO_LONG }
  return { ok: true, text }
}

export type ExcludedPart =
  | 'code'
  | 'diagrams'
  | 'images'
  | 'link_targets'
  | 'embedded'
  | 'rest_of_document'

export interface DocumentSnapshot {
  text: string
  excluded: ExcludedPart[]
}

export function excludedParts(doc: PmNode): ExcludedPart[] {
  const found = new Set<ExcludedPart>()
  doc.descendants((node) => {
    const name = node.type.name
    if (name === 'codeBlock') found.add('code')
    else if (name === 'image') found.add('images')
    else if (name === 'opaqueBlock') {
      found.add(String(node.attrs.raw ?? '').includes('agnes-diagram') ? 'diagrams' : 'embedded')
    } else if (node.isText) {
      if (node.marks.some((mark) => mark.type.name === 'code')) found.add('code')
      if (node.marks.some((mark) => mark.type.name === 'link')) found.add('link_targets')
    }
    return true
  })
  return Array.from(found)
}

export function documentSnapshot(editor: Editor): DocumentSnapshot {
  const content = (editor.getJSON().content ?? []).flatMap((node) => visible(node, ' | '))
  const text = serializeContent(editor, { type: 'doc', content }, false)
  return { text: text.trim() ? text : '', excluded: excludedParts(editor.state.doc) }
}

export function hasSummarizableText(doc: PmNode): boolean {
  let found = false
  doc.descendants((node) => {
    if (found || DROPPED.has(node.type.name)) return false
    if (node.isText) {
      if (node.text?.trim() && !node.marks.some((mark) => mark.type.name === 'code')) found = true
    } else if (node.type.name === 'image' && String(node.attrs.alt ?? '').trim()) {
      found = true
    } else if (MATH_NODES.has(node.type.name) && String(node.attrs.raw ?? '').trim()) {
      found = true
    }
    return true
  })
  return found
}

interface PreviewState {
  position: number
  text: string
}

export const summaryKey = new PluginKey<PreviewState | null>('artifactAssistantSummary')

function previewWidget(editor: Editor, text: string): HTMLElement {
  const box = document.createElement('div')
  box.setAttribute('contenteditable', 'false')
  box.setAttribute('role', 'note')
  box.dataset.assistantSummary = 'true'
  box.style.cssText =
    'display:block;margin:4px 0;padding:6px 10px;white-space:pre-wrap;' +
    'background:var(--ds-primary-tint);color:var(--ds-text-primary);' +
    'border-radius:var(--ds-radius-md)'
  const label = document.createElement('span')
  label.style.cssText =
    'position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap'
  label.textContent = 'Proposed summary: '
  const body = document.createElement('span')
  body.append(...emphasisNodes(editor, text))
  box.append(label, body)
  return box
}

export const SummaryPreview = Extension.create({
  name: 'artifactAssistantSummary',
  addProseMirrorPlugins() {
    const editor = this.editor
    return [
      new Plugin<PreviewState | null>({
        key: summaryKey,
        state: {
          init: () => null,
          apply(transaction, value) {
            const meta = transaction.getMeta(summaryKey) as PreviewState | null | undefined
            if (meta !== undefined) return meta
            if (!value || !transaction.docChanged) return value
            return { ...value, position: transaction.mapping.map(value.position) }
          },
        },
        props: {
          decorations(state) {
            const value = summaryKey.getState(state)
            if (!value) return null
            return DecorationSet.create(state.doc, [
              Decoration.widget(value.position, () => previewWidget(editor, value.text), {
                side: -1,
                key: `summary-${value.position}-${value.text}`,
              }),
            ])
          },
        },
      }),
    ]
  },
})

function dispatch(editor: Editor, meta: PreviewState | null): void {
  if (editor.isDestroyed) return
  editor.view.dispatch(editor.state.tr.setMeta(summaryKey, meta).setMeta('addToHistory', false))
}

export function showSummary(editor: Editor, position: number, text: string): void {
  dispatch(editor, { position, text })
}

export function clearSummary(editor: Editor): void {
  if (!editor.isDestroyed && summaryKey.getState(editor.state)) dispatch(editor, null)
}

export function summaryPreview(editor: Editor): PreviewState | null {
  return editor.isDestroyed ? null : (summaryKey.getState(editor.state) ?? null)
}

export function summaryShown(editor: Editor): boolean {
  return summaryPreview(editor) !== null
}
