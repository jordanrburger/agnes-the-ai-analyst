import { MATH_NODES, leafTextOf } from '../mathNodes'
import { Extension, type Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { SLIDE_BREAK_RULE_STYLE, SLIDE_BREAK_STYLE } from '../editorStyle'
import { topLevelStarts } from '../transaction'
import { currentBrand } from '../../../brand'

export const OUTLINE_BUDGET = 3300
export const MAX_BLOCKS = 300
const EXCERPT_STEPS = [120, 80, 50, 30, 16]
const TOO_LONG = 'This document is too long to split into slides in one request.'

export type SlideBlockType =
  | 'heading'
  | 'paragraph'
  | 'list'
  | 'table'
  | 'image'
  | 'diagram'
  | 'html'
  | 'code'
  | 'rule'
  | 'quote'
  | 'other'

export interface SlideBlock {
  type: SlideBlockType
  text: string
}

export type OutlineResult =
  | { ok: true; blocks: SlideBlock[]; starts: number[] }
  | { ok: false; reason: string }

export function blockType(node: PmNode): SlideBlockType {
  switch (node.type.name) {
    case 'heading':
      return 'heading'
    case 'paragraph': {
      let onlyImages = node.childCount > 0
      node.forEach((child) => {
        if (child.type.name !== 'image') onlyImages = false
      })
      return onlyImages ? 'image' : 'paragraph'
    }
    case 'bulletList':
    case 'orderedList':
    case 'taskList':
      return 'list'
    case 'table':
      return 'table'
    case 'codeBlock':
      return 'code'
    case 'horizontalRule':
      return 'rule'
    case 'blockquote':
      return 'quote'
    case 'opaqueBlock':
      return node.attrs.kind === 'mermaid' ? 'diagram' : 'html'
    default:
      return 'other'
  }
}

function plainText(node: PmNode): string {
  if (MATH_NODES.has(node.type.name)) return String(node.attrs.raw ?? '')
  return node.textBetween(0, node.content.size, ' ', leafTextOf).replace(/\s+/g, ' ').trim()
}

function escapedSize(text: string): number {
  let size = 0
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0
    if (char === '"' || char === '\\' || code < 0x20) size += 2
    else if (code < 0x7f) size += 1
    else size += code > 0xffff ? 12 : 6
  }
  return size
}

const TEXTLESS: ReadonlySet<SlideBlockType> = new Set(['image', 'diagram', 'html', 'rule'])

export function buildOutline(doc: PmNode): OutlineResult {
  if (doc.childCount < 2) {
    return {
      ok: false,
      reason: `Write a few paragraphs first, then ask ${currentBrand().full} to split them.`,
    }
  }
  if (doc.childCount > MAX_BLOCKS) return { ok: false, reason: TOO_LONG }
  const raw: SlideBlock[] = []
  doc.forEach((node) => {
    const type = blockType(node)
    raw.push({ type, text: TEXTLESS.has(type) ? '' : plainText(node) })
  })
  for (const limit of EXCERPT_STEPS) {
    const blocks = raw.map((block) => ({
      type: block.type,
      text: Array.from(block.text).slice(0, limit).join(''),
    }))
    const size = blocks.reduce(
      (sum, block, index) => sum + escapedSize(`${index} ${block.type} ${block.text}`) + 1,
      0,
    )
    if (size <= OUTLINE_BUDGET) return { ok: true, blocks, starts: topLevelStarts(doc) }
  }
  return { ok: false, reason: TOO_LONG }
}

interface BreakState {
  positions: number[]
}

export const slideBreaksKey = new PluginKey<BreakState | null>('artifactAssistantSlideBreaks')

function breakWidget(slide: number): HTMLElement {
  const line = document.createElement('div')
  line.setAttribute('contenteditable', 'false')
  line.setAttribute('role', 'separator')
  const text = `Slide ${slide} starts here (proposed)`
  line.setAttribute('aria-label', text)
  line.dataset.slideBreak = String(slide)
  line.style.cssText = SLIDE_BREAK_STYLE
  const rule = document.createElement('span')
  rule.style.cssText = SLIDE_BREAK_RULE_STYLE
  const label = document.createElement('span')
  label.textContent = text
  line.append(rule, label)
  return line
}

function slideNumber(doc: PmNode, position: number, index: number): number {
  let rules = 0
  doc.forEach((node, offset) => {
    if (offset < position && node.type.name === 'horizontalRule') rules += 1
  })
  return rules + index + 2
}

export const SlideBreaks = Extension.create({
  name: 'artifactAssistantSlideBreaks',
  addProseMirrorPlugins() {
    return [
      new Plugin<BreakState | null>({
        key: slideBreaksKey,
        state: {
          init: () => null,
          apply(transaction, value) {
            const meta = transaction.getMeta(slideBreaksKey) as BreakState | null | undefined
            if (meta !== undefined) return meta
            return transaction.docChanged ? null : value
          },
        },
        props: {
          decorations(state) {
            const value = slideBreaksKey.getState(state)
            if (!value) return null
            return DecorationSet.create(
              state.doc,
              value.positions.map((position, index) =>
                Decoration.widget(
                  position,
                  () => breakWidget(slideNumber(state.doc, position, index)),
                  { side: -1, key: `slide-break-${position}` },
                ),
              ),
            )
          },
        },
      }),
    ]
  },
})

function dispatch(editor: Editor, meta: BreakState | null): void {
  if (editor.isDestroyed) return
  editor.view.dispatch(editor.state.tr.setMeta(slideBreaksKey, meta).setMeta('addToHistory', false))
}

export function showSlideBreaks(editor: Editor, positions: number[]): void {
  dispatch(editor, { positions })
}

export function clearSlideBreaks(editor: Editor): void {
  if (!editor.isDestroyed && slideBreaksKey.getState(editor.state)) dispatch(editor, null)
}

export function slideBreaksShown(editor: Editor): boolean {
  return !editor.isDestroyed && Boolean(slideBreaksKey.getState(editor.state))
}

export function slideBreakPositions(editor: Editor): number[] | null {
  return editor.isDestroyed ? null : (slideBreaksKey.getState(editor.state)?.positions ?? null)
}
