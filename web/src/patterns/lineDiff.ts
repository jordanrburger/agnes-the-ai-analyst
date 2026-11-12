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
