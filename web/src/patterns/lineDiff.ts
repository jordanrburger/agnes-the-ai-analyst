export type DiffKind = 'same' | 'added' | 'removed'

export interface DiffLine {
  kind: DiffKind
  text: string
}

export const DIFF_ADDED_STYLE = {
  background: 'var(--ds-accent-success-bg)',
  color: 'var(--ds-accent-success-ink)',
  textDecoration: 'none',
}

export const DIFF_REMOVED_STYLE = {
  background: 'var(--ds-accent-danger-bg)',
  color: 'var(--ds-accent-danger-ink)',
}

export const LINE_DIFF_LIMIT = 400
export const WORD_DIFF_LIMIT = 1500

export function lineDiff(before: string, after: string): DiffLine[] | null {
  const a = before === '' ? [] : before.split('\n')
  const b = after === '' ? [] : after.split('\n')
  if (a.length > LINE_DIFF_LIMIT || b.length > LINE_DIFF_LIMIT) return null
  return sequenceDiff(a, b)
}

const words = (text: string): string[] => text.split(/(\s+)/).filter((token) => token !== '')

export function wordDiff(before: string, after: string): DiffLine[] | null {
  const a = words(before)
  const b = words(after)
  if (a.length > WORD_DIFF_LIMIT || b.length > WORD_DIFF_LIMIT) return null
  return sequenceDiff(a, b)
}

function sequenceDiff(a: readonly string[], b: readonly string[]): DiffLine[] {
  const lengths: number[][] = Array.from({ length: a.length + 1 }, () =>
    Array.from<number>({ length: b.length + 1 }).fill(0),
  )
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      lengths[i]![j] =
        a[i] === b[j]
          ? lengths[i + 1]![j + 1]! + 1
          : Math.max(lengths[i + 1]![j]!, lengths[i]![j + 1]!)
  const out: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: 'same', text: a[i]! })
      i++
      j++
    } else if (lengths[i + 1]![j]! >= lengths[i]![j + 1]!) {
      out.push({ kind: 'removed', text: a[i++]! })
    } else {
      out.push({ kind: 'added', text: b[j++]! })
    }
  }
  while (i < a.length) out.push({ kind: 'removed', text: a[i++]! })
  while (j < b.length) out.push({ kind: 'added', text: b[j++]! })
  return out
}

export interface DiffRow extends DiffLine {
  parts?: DiffLine[]
}

const MIN_SHARED = 0.5
const INLINE_WORD_BUDGET = 200_000

function sharedShare(parts: readonly DiffLine[]): number {
  let same = 0
  let total = 0
  for (const part of parts) {
    const size = part.text.trim().length
    total += size
    if (part.kind === 'same') same += size
  }
  return total === 0 ? 0 : same / total
}

function pairRows(removed: DiffLine[], added: DiffLine[], budget: { left: number }): DiffRow[] {
  const rows: DiffRow[] = removed.map((line) => ({ ...line }))
  const tail: DiffRow[] = added.map((line) => ({ ...line }))
  const paired = Math.min(removed.length, added.length)
  for (let n = 0; n < paired; n++) {
    const cost = words(removed[n]!.text).length * words(added[n]!.text).length
    if (cost > budget.left) continue
    budget.left -= cost
    const parts = wordDiff(removed[n]!.text, added[n]!.text)
    if (!parts || sharedShare(parts) < MIN_SHARED) continue
    rows[n]!.parts = parts.filter((part) => part.kind !== 'added')
    tail[n]!.parts = parts.filter((part) => part.kind !== 'removed')
  }
  return [...rows, ...tail]
}

export function inlineDiff(lines: readonly DiffLine[]): DiffRow[] {
  const out: DiffRow[] = []
  const budget = { left: INLINE_WORD_BUDGET }
  let removed: DiffLine[] = []
  let added: DiffLine[] = []
  const flush = () => {
    out.push(...pairRows(removed, added, budget))
    removed = []
    added = []
  }
  for (const line of lines) {
    if (line.kind === 'same') {
      flush()
      out.push(line)
    } else if (line.kind === 'removed') {
      if (added.length > 0) flush()
      removed.push(line)
    } else {
      added.push(line)
    }
  }
  flush()
  return out
}
