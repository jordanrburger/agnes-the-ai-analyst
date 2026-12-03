import { Fragment, type Node as PmNode } from '@tiptap/pm/model'
import { wordDiff } from '../../../patterns/lineDiff'
import { currentBrand } from '../../../brand'
import { blockLabel, clip, figureOf, isReplaceable, plainOf } from './outline'

export const MAX_EDIT_OPERATIONS = 200
const NAME_CHARS = 40

export type EditKind = 'move' | 'delete' | 'replace' | 'insert'

export interface EditOperation {
  kind: EditKind
  block?: number | null
  after?: number | null
  markdown?: string | null
}

export interface EditRow {
  id: string
  kind: EditKind
  title: string
  index: number | null
  removed: string | null
  before: string | null
  added: string | null
  from: string | null
  to: string | null
}

export interface EditMark {
  kind: 'replace' | 'delete' | 'move'
  index: number
}

export interface EditPlace {
  after: number
  label: string
  text: string | null
}

export type Candidate =
  | { ok: true; doc: PmNode; rows: EditRow[]; marks: EditMark[]; places: EditPlace[] }
  | { ok: false; reason: string }

export interface CandidateSource {
  parse: (markdown: string) => PmNode[] | null
  markdown?: (index: number) => string
  serialize?: (nodes: PmNode[]) => string
}

const CHANGE_CHARS = 30
const CHANGE_RUNS = 3

const CONTEXT_CHARS = 12
const WINDOW_CHARS = 80

function windowAround(text: string, start: number, end: number): string {
  const from = Math.max(0, start - CONTEXT_CHARS)
  const to = Math.min(text.length, text.length - end + CONTEXT_CHARS)
  const shown = text.slice(from, to).slice(0, WINDOW_CHARS)
  return `${from > 0 ? '…' : ''}${shown}${to < text.length || shown.length < to - from ? '…' : ''}`
}

function trimmedChange(before: string, after: string): string {
  if (before === after) return ''
  let start = 0
  while (start < before.length && start < after.length && before[start] === after[start]) start += 1
  let end = 0
  while (
    end < before.length - start &&
    end < after.length - start &&
    before[before.length - 1 - end] === after[after.length - 1 - end]
  ) {
    end += 1
  }
  return `“${windowAround(before, start, end)}” → “${windowAround(after, start, end)}”`
}

export function changeSummary(before: string, after: string): string {
  const quote = (text: string) => `“${clip(text, CHANGE_CHARS)}”`
  const parts = wordDiff(before, after)
  if (!parts) return trimmedChange(before, after)
  const runs: string[] = []
  let removed = ''
  let added = ''
  const flush = () => {
    const gone = removed.trim()
    const come = added.trim()
    removed = ''
    added = ''
    if (gone && come) runs.push(`${quote(gone)} → ${quote(come)}`)
    else if (gone) runs.push(`remove ${quote(gone)}`)
    else if (come) runs.push(`add ${quote(come)}`)
  }
  for (const part of parts) {
    if (part.kind === 'removed') removed += part.text
    else if (part.kind === 'added') added += part.text
    else if (part.text.trim() !== '') flush()
    else if (removed || added) {
      removed += part.text
      added += part.text
    }
  }
  flush()
  const shown = runs.slice(0, CHANGE_RUNS).join('; ')
  return runs.length > CHANGE_RUNS ? `${shown}; …` : shown
}

const NOUN: Record<string, string> = {
  heading: 'the heading',
  paragraph: 'the paragraph',
  bulletList: 'the list',
  orderedList: 'the list',
  taskList: 'the checklist',
  table: 'the table',
  blockquote: 'the quote',
  codeBlock: 'the code block',
  horizontalRule: 'the horizontal rule',
}

export function describeBlock(node: PmNode): string {
  const figure = figureOf(node)
  if (figure) return `the diagram “${clip(figure.caption, NAME_CHARS)}”`
  const name = node.type.name
  if (name === 'opaqueBlock') return 'the embedded block'
  let noun = NOUN[name] ?? 'the block'
  let text = clip(plainOf(node), NAME_CHARS)
  if (name === 'paragraph' && node.childCount > 0 && text === '') {
    let alt: string | null = null
    node.forEach((child) => {
      if (alt === null && child.type.name === 'image') alt = String(child.attrs.alt ?? '')
    })
    if (alt !== null) {
      noun = 'the image'
      text = clip(alt, NAME_CHARS)
    }
  }
  return text ? `${noun} “${text}”` : `${noun} (empty)`
}

function whole(value: unknown, low: number, high: number): number | null {
  if (typeof value !== 'number' || !Number.isInteger(value)) return null
  return value < low || value > high ? null : value
}

function failure(reason: string): Candidate {
  return { ok: false, reason }
}

export function buildCandidate(
  original: PmNode,
  operations: EditOperation[],
  source: CandidateSource,
): Candidate {
  const count = original.childCount
  const brand = currentBrand().full
  if (count === 0) return failure('The document is empty, so there is nothing to change.')
  if (operations.length === 0) return failure(`${brand} did not propose any change.`)
  if (operations.length > MAX_EDIT_OPERATIONS) {
    return failure(`${brand} proposed more than ${MAX_EDIT_OPERATIONS} changes at once.`)
  }
  const subjects = new Set<number>()
  const gone = new Set<number>()
  const replaced = new Map<number, PmNode[]>()
  const buckets = new Map<number, PmNode[]>()
  const rows: EditRow[] = []
  const marks: EditMark[] = []
  const places: EditPlace[] = []
  const markdownOf = source.markdown ?? ((index: number) => plainOf(original.child(index)))
  const staged: { kind: EditKind; block: number | null; after: number | null }[] = []

  for (const operation of operations) {
    const kind = operation.kind
    if (kind !== 'move' && kind !== 'delete' && kind !== 'replace' && kind !== 'insert') {
      return failure(`${brand} proposed a change the editor does not know.`)
    }
    let block: number | null = null
    let after: number | null = null
    if (kind !== 'insert') {
      block = whole(operation.block, 0, count - 1)
      if (block === null)
        return failure(`${brand} pointed at a part of the document that is not there.`)
      if (subjects.has(block)) return failure(`${brand} proposed two changes to the same part.`)
      subjects.add(block)
    }
    if (kind === 'move' || kind === 'insert') {
      after = whole(operation.after, -1, count - 1)
      if (after === null)
        return failure(`${brand} pointed at a place in the document that is not there.`)
      if (kind === 'move' && after === block)
        return failure(`${brand} proposed moving a part onto itself.`)
    }
    if ((kind === 'move' || kind === 'delete') && block !== null) gone.add(block)
    staged.push({ kind, block, after })
  }
  for (const item of staged) {
    if (item.after !== null && gone.has(item.after)) {
      return failure(`${brand} placed something after a part that it also moves or deletes.`)
    }
  }

  const parsed = new Map<number, PmNode[]>()
  for (const [index, operation] of operations.entries()) {
    const item = staged[index]
    if (!item || (item.kind !== 'replace' && item.kind !== 'insert')) continue
    if (item.kind === 'replace' && item.block !== null) {
      if (!isReplaceable(original.child(item.block))) {
        return failure(`${brand} tried to rewrite a part the editor can only move or delete.`)
      }
    }
    const text = typeof operation.markdown === 'string' ? operation.markdown : ''
    if (!text.trim()) return failure(`${brand} proposed a change with no text.`)
    const nodes = source.parse(text)
    if (nodes === null || nodes.length === 0) {
      return failure(`The editor could not read the text ${brand} wrote.`)
    }
    parsed.set(index, nodes)
    if (item.kind === 'replace' && item.block !== null) replaced.set(item.block, nodes)
  }

  const place = (index: number): string => {
    if (index < 0) return 'the top'
    const last = replaced.get(index)?.at(-1)
    return `after ${describeBlock(last ?? original.child(index))}`
  }
  const serialize = source.serialize ?? ((nodes: PmNode[]) => nodes.map(plainOf).join('\n'))

  for (const [index] of operations.entries()) {
    const item = staged[index]
    if (!item) continue
    const id = `change-${index}`
    const nodes = parsed.get(index) ?? []
    if (item.kind === 'replace' && item.block !== null) {
      const node = original.child(item.block)
      const before = markdownOf(item.block)
      const after = serialize(nodes)
      const change = changeSummary(before, after)
      marks.push({ kind: 'replace', index: item.block })
      rows.push({
        id,
        kind: 'replace',
        title: `Change ${describeBlock(node)}${change ? `: ${change}` : ''}`,
        index: item.block,
        removed: null,
        before,
        added: after,
        from: null,
        to: null,
      })
    } else if (item.kind === 'delete' && item.block !== null) {
      const node = original.child(item.block)
      marks.push({ kind: 'delete', index: item.block })
      rows.push({
        id,
        kind: 'delete',
        title: `Delete ${describeBlock(node)}`,
        index: item.block,
        removed: isReplaceable(node) ? markdownOf(item.block) : blockLabel(node),
        before: null,
        added: null,
        from: null,
        to: null,
      })
    } else if (item.kind === 'move' && item.block !== null && item.after !== null) {
      const node = original.child(item.block)
      const bucket = buckets.get(item.after) ?? []
      bucket.push(node)
      buckets.set(item.after, bucket)
      marks.push({ kind: 'move', index: item.block })
      places.push({ after: item.after, label: `Moves here: ${describeBlock(node)}`, text: null })
      rows.push({
        id,
        kind: 'move',
        title: `Move ${describeBlock(node)}`,
        index: item.block,
        removed: null,
        before: null,
        added: null,
        from:
          item.block === 0 ? 'the top' : `after ${describeBlock(original.child(item.block - 1))}`,
        to: place(item.after),
      })
    } else if (item.kind === 'insert' && item.after !== null) {
      const bucket = buckets.get(item.after) ?? []
      bucket.push(...nodes)
      buckets.set(item.after, bucket)
      places.push({
        after: item.after,
        label: 'New text',
        text: serialize(nodes),
      })
      rows.push({
        id,
        kind: 'insert',
        title: `Add text ${place(item.after)}`,
        index: item.after < 0 ? null : item.after,
        removed: null,
        before: null,
        added: serialize(nodes),
        from: null,
        to: null,
      })
    }
  }

  const out: PmNode[] = [...(buckets.get(-1) ?? [])]
  original.forEach((node, _offset, index) => {
    if (!gone.has(index)) out.push(...(replaced.get(index) ?? [node]))
    if (!gone.has(index)) out.push(...(buckets.get(index) ?? []))
  })
  if (out.length === 0) {
    const empty = original.type.schema.nodes.paragraph?.create()
    if (!empty) return failure('The change would leave the document empty.')
    out.push(empty)
  }
  let doc: PmNode
  try {
    doc = original.copy(Fragment.fromArray(out))
    doc.check()
  } catch {
    return failure('The changes do not fit together, so nothing was changed.')
  }
  if (doc.eq(original)) return failure('The changes would leave the document as it is.')
  return { ok: true, doc, rows, marks, places }
}
