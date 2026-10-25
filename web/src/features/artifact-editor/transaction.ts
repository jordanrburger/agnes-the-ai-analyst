import { Editor, type AnyExtension, type JSONContent } from '@tiptap/core'
import { closeHistory } from '@tiptap/pm/history'
import { Node as PmNode, Slice } from '@tiptap/pm/model'
import type { Transaction } from '@tiptap/pm/state'
import { parseFigure } from './diagramSvg'
import { serializeBody, verifyRoundTrip } from './document'
import type { EditorMode } from './frontMatter'
import { findRefusal } from './guard'

export interface RangeChange {
  from: number
  to: number
  markdown: string
  expectedSliceKey?: string
}

export type ApplyResult = 'applied' | 'refused'

export function sliceKey(editor: Editor, from: number, to: number): string {
  return JSON.stringify(editor.state.doc.slice(from, to, true).toJSON())
}

function candidateHolds(candidate: PmNode, extensions: () => AnyExtension[]): boolean {
  const scratch = new Editor({ extensions: extensions(), content: candidate.toJSON() })
  try {
    const body = serializeBody(scratch)
    return findRefusal(body) === null && verifyRoundTrip(scratch, body, extensions) === null
  } finally {
    scratch.destroy()
  }
}

export function applyRange(
  editor: Editor,
  change: RangeChange,
  extensions: () => AnyExtension[],
): ApplyResult {
  if (editor.isDestroyed || !editor.isEditable) return 'refused'
  const { doc, schema } = editor.state
  const { from, to } = change
  if (!Number.isInteger(from) || !Number.isInteger(to)) return 'refused'
  if (from < 0 || to < from || to > doc.content.size) return 'refused'
  if (
    change.expectedSliceKey !== undefined &&
    sliceKey(editor, from, to) !== change.expectedSliceKey
  ) {
    return 'refused'
  }
  const markdown = change.markdown.replace(/\r\n/g, '\n')
  if (!markdown.trim() || findRefusal(markdown) !== null) return 'refused'
  const manager = editor.markdown
  if (!manager) return 'refused'
  try {
    const parsed = PmNode.fromJSON(schema, manager.parse(markdown))
    const first = parsed.firstChild
    if (!first) return 'refused'
    const tr = editor.state.tr
    const $from = doc.resolve(from)
    const $to = doc.resolve(to)
    const inline =
      parsed.childCount === 1 &&
      first.isTextblock &&
      $from.sameParent($to) &&
      $from.parent.inlineContent &&
      (first.type === $from.parent.type || first.type.name === 'paragraph')
    if (inline) tr.replaceWith(from, to, first.content)
    else tr.replaceRange(from, to, new Slice(parsed.content, 0, 0))
    if (!tr.docChanged) return 'refused'
    tr.doc.check()
    if (!candidateHolds(tr.doc, extensions)) return 'refused'
    commit(editor, tr)
    return 'applied'
  } catch {
    return 'refused'
  }
}

function commit(editor: Editor, tr: Transaction): void {
  tr.setMeta('addToHistory', true)
  editor.view.dispatch(closeHistory(tr))
  editor.view.dispatch(closeHistory(editor.view.state.tr))
}

export function topLevelStarts(doc: PmNode): number[] {
  const starts: number[] = []
  doc.forEach((_node, offset) => starts.push(offset))
  return starts
}

export function insertSlideBreaks(
  editor: Editor,
  positions: number[],
  extensions: () => AnyExtension[],
): ApplyResult {
  if (editor.isDestroyed || !editor.isEditable) return 'refused'
  const { doc, schema } = editor.state
  const rule = schema.nodes.horizontalRule
  if (!rule || positions.length === 0) return 'refused'
  const starts = topLevelStarts(doc)
  let previous = 0
  for (const position of positions) {
    const index = starts.indexOf(position)
    if (!Number.isInteger(position) || position <= previous || index < 1) return 'refused'
    if (doc.child(index).type === rule || doc.child(index - 1).type === rule) return 'refused'
    previous = position
  }
  try {
    const tr = editor.state.tr
    for (const position of [...positions].reverse()) tr.insert(position, rule.create())
    if (!tr.docChanged) return 'refused'
    tr.doc.check()
    if (!candidateHolds(tr.doc, extensions)) return 'refused'
    commit(editor, tr)
    return 'applied'
  } catch {
    return 'refused'
  }
}

function isBlankParagraph(node: PmNode): boolean {
  if (node.type.name !== 'paragraph') return false
  let blank = true
  node.forEach((child) => {
    if (!child.isText || (child.text ?? '').trim() !== '') blank = false
  })
  return blank
}

const SUMMARY_MARKS: ReadonlySet<string> = new Set(['bold', 'italic'])

function plainSummary(paragraph: PmNode): boolean {
  let plain = true
  paragraph.forEach((child) => {
    if (!child.isText || child.marks.some((mark) => !SUMMARY_MARKS.has(mark.type.name)))
      plain = false
  })
  return plain
}

export function summaryPosition(doc: PmNode, mode: EditorMode = 'document'): number {
  const isRule = (i: number) => doc.child(i).type.name === 'horizontalRule'
  let leading = 0
  while (leading < doc.childCount && isRule(leading)) leading += 1
  let title = mode === 'slides' ? leading : 0
  while (
    title < doc.childCount &&
    ((mode === 'document' && isRule(title)) || isBlankParagraph(doc.child(title)))
  )
    title += 1
  const first = title < doc.childCount ? doc.child(title) : null
  const index = first?.type.name === 'heading' ? title + 1 : leading
  let position = 0
  for (let i = 0; i < index; i += 1) position += doc.child(i).nodeSize
  return position
}

export function insertSummary(
  editor: Editor,
  position: number,
  markdown: string,
  extensions: () => AnyExtension[],
  mode: EditorMode = 'document',
): ApplyResult {
  if (editor.isDestroyed || !editor.isEditable) return 'refused'
  const { doc, schema } = editor.state
  if (position !== summaryPosition(doc, mode)) return 'refused'
  const text = markdown.replace(/\r\n/g, '\n')
  if (!text.trim() || findRefusal(text) !== null) return 'refused'
  const manager = editor.markdown
  if (!manager) return 'refused'
  try {
    const parsed = PmNode.fromJSON(schema, manager.parse(text))
    if (parsed.childCount !== 1 || parsed.firstChild?.type.name !== 'paragraph') return 'refused'
    if (!plainSummary(parsed.firstChild)) return 'refused'
    const tr = editor.state.tr.insert(position, parsed.content)
    if (!tr.docChanged) return 'refused'
    tr.doc.check()
    if (!candidateHolds(tr.doc, extensions)) return 'refused'
    commit(editor, tr)
    return 'applied'
  } catch {
    return 'refused'
  }
}

function withoutAutolinks(node: JSONContent, source: string): JSONContent {
  const explicit = new Set(
    Array.from(source.matchAll(/\]\(\s*<?([^)\s>]+)/g), (match) => match[1] as string),
  )
  const clean = (item: JSONContent): JSONContent => ({
    ...item,
    ...(item.marks
      ? {
          marks: item.marks.filter(
            (mark) => mark.type !== 'link' || explicit.has(String(mark.attrs?.href ?? '')),
          ),
        }
      : {}),
    ...(item.content ? { content: item.content.map(clean) } : {}),
  })
  return clean(node)
}

export function insertMarkdown(
  editor: Editor,
  position: number,
  markdown: string,
  extensions: () => AnyExtension[],
): ApplyResult {
  if (editor.isDestroyed || !editor.isEditable) return 'refused'
  const { doc, schema } = editor.state
  const text = markdown.replace(/\r\n/g, '\n')
  if (!text.trim() || findRefusal(text) !== null) return 'refused'
  if (position !== doc.content.size && !topLevelStarts(doc).includes(position)) return 'refused'
  const manager = editor.markdown
  if (!manager) return 'refused'
  try {
    const parsed = PmNode.fromJSON(schema, withoutAutolinks(manager.parse(text), text))
    if (parsed.childCount === 0) return 'refused'
    const blankOnly = doc.childCount === 1 && isBlankParagraph(doc.child(0))
    const tr = blankOnly
      ? editor.state.tr.replaceWith(0, doc.content.size, parsed.content)
      : editor.state.tr.insert(position, parsed.content)
    if (!tr.docChanged) return 'refused'
    tr.doc.check()
    if (!candidateHolds(tr.doc, extensions)) return 'refused'
    commit(editor, tr)
    return 'applied'
  } catch {
    return 'refused'
  }
}

export function insertDiagram(
  editor: Editor,
  position: number,
  figureHtml: string,
  extensions: () => AnyExtension[],
): ApplyResult {
  if (editor.isDestroyed || !editor.isEditable) return 'refused'
  const { doc, schema } = editor.state
  const type = schema.nodes.opaqueBlock
  const raw = figureHtml.replace(/\r\n/g, '\n').replace(/\n+$/, '')
  if (!type || parseFigure(raw) === null || /\n[ \t]*\n/.test(raw)) return 'refused'
  if (position !== doc.content.size && !topLevelStarts(doc).includes(position)) return 'refused'
  try {
    const tr = editor.state.tr.insert(position, type.create({ raw, kind: 'html' }))
    if (!tr.docChanged) return 'refused'
    tr.doc.check()
    if (!candidateHolds(tr.doc, extensions)) return 'refused'
    commit(editor, tr)
    return 'applied'
  } catch {
    return 'refused'
  }
}
