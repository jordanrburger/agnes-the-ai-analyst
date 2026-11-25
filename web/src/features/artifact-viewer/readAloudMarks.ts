export interface ReadingMark {
  part: number
  at: number
  text: string
  block: boolean
}

export interface ReadingSpot {
  part: number
  at: number
}

const QUERY_CHARS = 80
const CONTEXT_CHARS = 32
const SHORT_QUERY = 24

function plain(text: string): string {
  return text.normalize('NFC').replace(/\s+/g, ' ').trim().toLowerCase()
}

export function markFor(marks: readonly ReadingMark[], exact: string, before = ''): number | null {
  if (!marks.length) return null
  const starts: number[] = []
  let doc = ''
  for (const mark of marks) {
    if (doc) doc += ' '
    starts.push(doc.length)
    doc += plain(mark.text)
  }
  const query = plain(exact).slice(0, QUERY_CHARS)
  if (!query) return null
  const context = plain(before).slice(-CONTEXT_CHARS)
  let found = -1
  if (context) {
    for (const glue of [' ', '']) {
      const at = doc.indexOf(context + glue + query)
      if (at >= 0) {
        found = at + context.length + glue.length
        break
      }
    }
  }
  if (found < 0) found = doc.indexOf(query)
  if (found < 0 && query.length > SHORT_QUERY) found = doc.indexOf(query.slice(0, SHORT_QUERY))
  if (found < 0) return null
  let index = 0
  while ((starts[index + 1] ?? Infinity) <= found) index += 1
  return index
}

function before(a: ReadingSpot, b: ReadingSpot): boolean {
  return a.part < b.part || (a.part === b.part && a.at < b.at)
}

export function paragraphStep(
  marks: readonly ReadingMark[],
  now: ReadingSpot,
  step: -1 | 1,
  graceAt = 0,
): ReadingSpot | null {
  const blocks = marks.filter((m) => m.block)
  if (!blocks.length) return null
  let current = -1
  blocks.forEach((m, i) => {
    if (!before(now, m)) current = i
  })
  if (step === 1) {
    const next = blocks[current + 1]
    return next ? { part: next.part, at: next.at } : null
  }
  const here = blocks[current]
  if (here && before({ part: here.part, at: here.at + graceAt }, now))
    return { part: here.part, at: here.at }
  const previous = blocks[Math.max(0, current - 1)]
  return previous ? { part: previous.part, at: previous.at } : null
}
