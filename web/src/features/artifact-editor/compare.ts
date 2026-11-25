import { Editor } from '@tiptap/core'
import { diffArrays, diffLines, structuredPatch } from 'diff'
import { protectEmbedLookalikes } from './embedLink'
import { editorExtensions } from './extensions'
import { protectSizeLookalikes, restoreSizeLookalikes } from './resizableImage'

export const COMPARE_MAX_CHARS = 2_000_000
const COMPARE_TIMEOUT_MS = 4000
const CONTEXT_LINES = 3

export type Segment =
  | { kind: 'same'; text: string }
  | { kind: 'change'; id: number; mine: string; theirs: string }

export type ChangeSegment = Extract<Segment, { kind: 'change' }>

export interface CodeHunk {
  header: string
  lines: { kind: 'same' | 'added' | 'removed'; text: string }[]
}

export interface BlockRow {
  kind: 'same' | 'mine' | 'theirs'
  blocks: string[]
}

export function normalizeText(text: string): string {
  return text.replace(/\r\n/g, '\n')
}

export function tooLargeToCompare(mine: string, theirs: string): boolean {
  return mine.length > COMPARE_MAX_CHARS || theirs.length > COMPARE_MAX_CHARS
}

export function segments(mine: string, theirs: string): Segment[] | null {
  const parts = diffLines(mine, theirs, { timeout: COMPARE_TIMEOUT_MS })
  if (!parts) return null
  const out: Segment[] = []
  let pending: { mine: string; theirs: string } | null = null
  let next = 0
  const flush = () => {
    if (pending) out.push({ kind: 'change', id: next++, ...pending })
    pending = null
  }
  for (const part of parts) {
    if (!part.added && !part.removed) {
      flush()
      out.push({ kind: 'same', text: part.value })
      continue
    }
    pending ??= { mine: '', theirs: '' }
    if (part.added) pending.theirs += part.value
    else pending.mine += part.value
  }
  flush()
  return out
}

export function changesOf(list: Segment[]): ChangeSegment[] {
  return list.filter((segment): segment is ChangeSegment => segment.kind === 'change')
}

export function compile(list: Segment[], takeNew: ReadonlySet<number>): string {
  return list
    .map((segment) =>
      segment.kind === 'same'
        ? segment.text
        : takeNew.has(segment.id)
          ? segment.theirs
          : segment.mine,
    )
    .join('')
}

export function codeHunks(mine: string, theirs: string): CodeHunk[] | null {
  const patch = structuredPatch('your copy', 'newest version', mine, theirs, '', '', {
    context: CONTEXT_LINES,
    timeout: COMPARE_TIMEOUT_MS,
  })
  if (!patch) return null
  return patch.hunks.map((hunk) => ({
    header: `@@ -${hunk.oldStart},${hunk.oldLines} +${hunk.newStart},${hunk.newLines} @@`,
    lines: hunk.lines
      .filter((line) => !line.startsWith('\\'))
      .map((line) => ({
        kind: line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' : 'same',
        text: line.slice(1),
      })),
  }))
}

export function splitBlocks(markdownBody: string): string[] {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdownBody,
    contentType: 'markdown',
    editable: false,
  })
  try {
    const manager = editor.markdown
    const blocks: string[] = []
    editor.state.doc.forEach((node) => {
      const json = node.toJSON()
      blocks.push(
        manager
          ? restoreSizeLookalikes(
              manager.serialize(
                protectSizeLookalikes(protectEmbedLookalikes({ type: 'doc', content: [json] })),
              ),
            ).trim()
          : JSON.stringify(json),
      )
    })
    return blocks
  } finally {
    editor.destroy()
  }
}

export function blockRows(mine: string[], theirs: string[]): BlockRow[] | null {
  const parts = diffArrays(mine, theirs, { timeout: COMPARE_TIMEOUT_MS })
  if (!parts) return null
  const rows: BlockRow[] = []
  let i = 0
  let j = 0
  for (const part of parts) {
    const count = part.value.length
    if (part.added) {
      rows.push({ kind: 'theirs', blocks: theirs.slice(j, j + count) })
      j += count
    } else if (part.removed) {
      rows.push({ kind: 'mine', blocks: mine.slice(i, i + count) })
      i += count
    } else {
      rows.push({ kind: 'same', blocks: theirs.slice(j, j + count) })
      i += count
      j += count
    }
  }
  return rows
}
