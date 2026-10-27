import { Fragment, type Node as PmNode } from '@tiptap/pm/model'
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

function position(doc: PmNode, after: number): string {
  return after < 0 ? 'the top' : `after ${describeBlock(doc.child(after))}`
}

export function buildCandidate(
  original: PmNode,
  operations: EditOperation[],
  source: CandidateSource,
): Candidate {
  const count = original.childCount
  if (count === 0) return failure('The document is empty, so there is nothing to change.')
  if (operations.length === 0) return failure('Agnes did not propose any change.')
  if (operations.length > MAX_EDIT_OPERATIONS) {
    return failure(`Agnes proposed more than ${MAX_EDIT_OPERATIONS} changes at once.`)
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
      return failure('Agnes proposed a change the editor does not know.')
    }
    let block: number | null = null
    let after: number | null = null
    if (kind !== 'insert') {
      block = whole(operation.block, 0, count - 1)
      if (block === null)
        return failure('Agnes pointed at a part of the document that is not there.')
      if (subjects.has(block)) return failure('Agnes proposed two changes to the same part.')
      subjects.add(block)
    }
    if (kind === 'move' || kind === 'insert') {
      after = whole(operation.after, -1, count - 1)
      if (after === null)
        return failure('Agnes pointed at a place in the document that is not there.')
      if (kind === 'move' && after === block)
        return failure('Agnes proposed moving a part onto itself.')
    }
    if ((kind === 'move' || kind === 'delete') && block !== null) gone.add(block)
    staged.push({ kind, block, after })
  }
  for (const item of staged) {
    if (item.after !== null && gone.has(item.after)) {
      return failure('Agnes placed something after a part that it also moves or deletes.')
    }
  }

  const parsed = new Map<number, PmNode[]>()
  for (const [index, operation] of operations.entries()) {
    const item = staged[index]
    if (!item || (item.kind !== 'replace' && item.kind !== 'insert')) continue
    if (item.kind === 'replace' && item.block !== null) {
      if (!isReplaceable(original.child(item.block))) {
        return failure('Agnes tried to rewrite a part the editor can only move or delete.')
      }
    }
    const text = typeof operation.markdown === 'string' ? operation.markdown : ''
    if (!text.trim()) return failure('Agnes proposed a change with no text.')
    const nodes = source.parse(text)
    if (nodes === null || nodes.length === 0) {
      return failure('The editor could not read the text Agnes wrote.')
    }
    parsed.set(index, nodes)
  }

  for (const [index, operation] of operations.entries()) {
    const item = staged[index]
    if (!item) continue
    const id = `change-${index}`
    const nodes = parsed.get(index) ?? []
    if (item.kind === 'replace' && item.block !== null) {
      const node = original.child(item.block)
      replaced.set(item.block, nodes)
      marks.push({ kind: 'replace', index: item.block })
      rows.push({
        id,
        kind: 'replace',
        title: `Change ${describeBlock(node)}`,
        index: item.block,
        removed: null,
        before: markdownOf(item.block),
        added: String(operation.markdown ?? ''),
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
        from: position(original, item.block - 1),
        to: position(original, item.after),
      })
    } else if (item.kind === 'insert' && item.after !== null) {
      const bucket = buckets.get(item.after) ?? []
      bucket.push(...nodes)
      buckets.set(item.after, bucket)
      places.push({
        after: item.after,
        label: 'New text',
        text: String(operation.markdown ?? ''),
      })
      rows.push({
        id,
        kind: 'insert',
        title: `Add text ${position(original, item.after)}`,
        index: item.after < 0 ? null : item.after,
        removed: null,
        before: null,
        added: String(operation.markdown ?? ''),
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

export interface DiffPiece {
  text: string
  kind: 'same' | 'removed' | 'added'
}

const MAX_DIFF_WORDS = 400

export function wordDiff(before: string, after: string): DiffPiece[] {
  const a = before.match(/\s+|\S+/g) ?? []
  const b = after.match(/\s+|\S+/g) ?? []
  if (a.length > MAX_DIFF_WORDS || b.length > MAX_DIFF_WORDS) {
    const whole: DiffPiece[] = [
      { text: before, kind: 'removed' },
      { text: after, kind: 'added' },
    ]
    return whole.filter((piece) => piece.text !== '')
  }
  const table: number[][] = Array.from({ length: a.length + 1 }, () =>
    new Array<number>(b.length + 1).fill(0),
  )
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      const row = table[i] as number[]
      row[j] =
        a[i] === b[j]
          ? ((table[i + 1] as number[])[j + 1] as number) + 1
          : Math.max((table[i + 1] as number[])[j] as number, row[j + 1] as number)
    }
  }
  const pieces: DiffPiece[] = []
  const push = (text: string, kind: DiffPiece['kind']) => {
    const last = pieces[pieces.length - 1]
    if (last && last.kind === kind) last.text += text
    else pieces.push({ text, kind })
  }
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push(a[i] as string, 'same')
      i += 1
      j += 1
    } else if (
      ((table[i + 1] as number[])[j] as number) >= ((table[i] as number[])[j + 1] as number)
    ) {
      push(a[i] as string, 'removed')
      i += 1
    } else {
      push(b[j] as string, 'added')
      j += 1
    }
  }
  while (i < a.length) push(a[i++] as string, 'removed')
  while (j < b.length) push(b[j++] as string, 'added')
  return pieces
}
