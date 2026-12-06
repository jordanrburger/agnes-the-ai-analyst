import type { TranscriptItem } from './model'

const BLOCK_GAP_MS = 60 * 60_000

export const timeMarks = (items: readonly TranscriptItem[]): ReadonlyMap<number, string> => {
  const marks = new Map<number, string>()
  let last: number | null = null
  items.forEach((item, index) => {
    if (item.kind !== 'message' || !item.message.createdAt) return
    const at = Date.parse(item.message.createdAt)
    if (Number.isNaN(at)) return
    if (last === null || at - last >= BLOCK_GAP_MS) marks.set(index, item.message.createdAt)
    last = at
  })
  return marks
}
