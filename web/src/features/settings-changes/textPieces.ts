import { type DiffLine, lineDiff, wordDiff } from '../../patterns/lineDiff'

export type TextPiece =
  | { kind: 'gap' }
  | { kind: 'added' | 'removed'; text: string }
  | { kind: 'edited'; parts: DiffLine[] }

const LONG_TEXT_CHARS = 120
const MIN_SHARED_WORDS = 0.4

const blank = (line: DiffLine) => line.text.trim() === ''

export const isLongText = (before: unknown, after: unknown): boolean =>
  typeof before === 'string' &&
  typeof after === 'string' &&
  before.trim() !== '' &&
  after.trim() !== '' &&
  [before, after].some((text) => text.includes('\n') || text.length > LONG_TEXT_CHARS)

const sharedShare = (parts: readonly DiffLine[]): number => {
  const words = parts.filter((part) => part.text.trim() !== '')
  const same = words.filter((part) => part.kind === 'same').length
  return words.length === 0 ? 0 : same / words.length
}

const isSpace = (part: DiffLine) => part.text.trim() === ''

export const groupedWords = (parts: readonly DiffLine[]): DiffLine[] => {
  const out: DiffLine[] = []
  const run = { removed: '', added: '', removedGap: '', addedGap: '', tail: '' }
  const flush = () => {
    if (run.removed) out.push({ kind: 'removed', text: run.removed })
    if (run.removed && run.added) out.push({ kind: 'same', text: ' ' })
    if (run.added) out.push({ kind: 'added', text: run.added })
    if (run.tail) out.push({ kind: 'same', text: run.tail })
    Object.assign(run, { removed: '', added: '', removedGap: '', addedGap: '', tail: '' })
  }
  for (const part of parts) {
    const open = run.removed !== '' || run.added !== ''
    if (isSpace(part) && open) {
      run.removedGap += part.text
      run.addedGap += part.text
      run.tail += part.text
    } else if (isSpace(part)) {
      out.push({ kind: 'same', text: part.text })
    } else if (part.kind === 'same') {
      flush()
      out.push(part)
    } else if (part.kind === 'removed') {
      run.removed += run.removed ? run.removedGap + part.text : part.text
      run.removedGap = ''
      run.tail = ''
    } else {
      run.added += run.added ? run.addedGap + part.text : part.text
      run.addedGap = ''
      run.tail = ''
    }
  }
  flush()
  return out
}

const pairUp = (removed: string[], added: string[]): TextPiece[] => {
  const out: TextPiece[] = []
  const paired = Math.min(removed.length, added.length)
  for (let n = 0; n < paired; n++) {
    const parts = wordDiff(removed[n]!, added[n]!)
    if (parts && sharedShare(parts) >= MIN_SHARED_WORDS)
      out.push({ kind: 'edited', parts: groupedWords(parts) })
    else out.push({ kind: 'removed', text: removed[n]! }, { kind: 'added', text: added[n]! })
  }
  for (const text of removed.slice(paired)) out.push({ kind: 'removed', text })
  for (const text of added.slice(paired)) out.push({ kind: 'added', text })
  return out
}

export function textChanges(before: string, after: string): TextPiece[] | null {
  const lines = lineDiff(before, after)
  if (lines === null) return null
  const out: TextPiece[] = []
  let removed: string[] = []
  let added: string[] = []
  let skipped = false
  const flush = () => {
    if (removed.length === 0 && added.length === 0) return
    if (skipped) out.push({ kind: 'gap' })
    skipped = false
    out.push(...pairUp(removed, added))
    removed = []
    added = []
  }
  for (const line of lines) {
    if (blank(line)) continue
    if (line.kind === 'same') {
      flush()
      skipped = true
    } else if (line.kind === 'removed') {
      if (added.length > 0) flush()
      removed.push(line.text)
    } else {
      added.push(line.text)
    }
  }
  flush()
  if (skipped && out.length > 0) out.push({ kind: 'gap' })
  return out
}
